import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

import asyncpg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

load_dotenv(Path(__file__).resolve().parent.parent / '.env.development.local')
pool: asyncpg.Pool | None = None
pool_lock = asyncio.Lock()


def database_url() -> str:
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL is not configured')
    parts = urlsplit(url)
    # asyncpg does not accept libpq's channel_binding option; TLS remains enabled.
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query) if key != 'channel_binding'])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


async def get_pool() -> asyncpg.Pool:
    global pool
    async with pool_lock:
        if pool is None:
            pool = await asyncpg.create_pool(dsn=database_url(), min_size=1, max_size=4, statement_cache_size=0, timeout=10)
        return pool


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    global pool
    if pool is not None:
        await pool.close()
        pool = None


app = FastAPI(title='Quest API', version='1.0.0', description='Create and retrieve quests with one to three hearts.', lifespan=lifespan)


class QuestCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Annotated[str, Field(min_length=1, max_length=120)] = 'Untitled quest'
    hearts: Annotated[int, Field(strict=True, ge=1, le=3)]

    @field_validator('title')
    @classmethod
    def validate_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Title cannot be blank')
        return value


class Quest(BaseModel):
    id: UUID
    title: str
    hearts: int
    created_at: datetime


@app.get('/', include_in_schema=False)
async def console():
    return FileResponse(Path(__file__).resolve().parent.parent / 'public' / 'quest-console.html')


@app.post('/quests', response_model=Quest, status_code=status.HTTP_201_CREATED)
async def create_quest(quest: QuestCreate):
    try:
        db = await get_pool()
        row = await db.fetchrow('INSERT INTO quest_api_quests (id, title, hearts) VALUES ($1, $2, $3) RETURNING id, title, hearts, created_at', uuid4(), quest.title, quest.hearts)
    except (asyncpg.PostgresError, OSError, RuntimeError, asyncio.TimeoutError):
        raise HTTPException(status_code=503, detail='Quest storage is unavailable') from None
    return dict(row)


@app.get('/quests/{quest_id}', response_model=Quest)
async def get_quest(quest_id: str):
    try:
        identifier = UUID(quest_id)
    except ValueError:
        raise HTTPException(status_code=404, detail='Quest not found') from None
    try:
        db = await get_pool()
        row = await db.fetchrow('SELECT id, title, hearts, created_at FROM quest_api_quests WHERE id = $1', identifier)
    except (asyncpg.PostgresError, OSError, RuntimeError, asyncio.TimeoutError):
        raise HTTPException(status_code=503, detail='Quest storage is unavailable') from None
    if row is None:
        raise HTTPException(status_code=404, detail='Quest not found')
    return dict(row)
