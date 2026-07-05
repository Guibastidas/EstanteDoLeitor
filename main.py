"""
HQ Manager - Backend FastAPI
v4.0.0 - Todas as 22 correções aplicadas
"""

import os
import io
import csv
import json
import requests
from datetime import datetime, date
from typing import List, Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Depends, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, Boolean, Text, ForeignKey, func, case, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session, relationship

# ==================== CONFIGURAÇÃO COMICVINE ====================
# Crie uma chave gratuita em https://comicvine.gamespot.com/api/ e defina
# a variável de ambiente COMICVINE_API_KEY (no Railway: Settings > Variables).

COMICVINE_API_KEY = os.getenv("COMICVINE_API_KEY")
COMICVINE_BASE_URL = "https://comicvine.gamespot.com/api"
COMICVINE_HEADERS = {"User-Agent": "HQManager/1.0 (app pessoal de controle de HQs)"}


def comicvine_get(path: str, params: dict) -> dict:
    if not COMICVINE_API_KEY:
        raise HTTPException(
            status_code=400,
            detail="COMICVINE_API_KEY não configurada. Crie uma chave gratuita em "
                   "https://comicvine.gamespot.com/api/ e adicione como variável de "
                   "ambiente COMICVINE_API_KEY."
        )
    query = {"api_key": COMICVINE_API_KEY, "format": "json", **params}
    try:
        resp = requests.get(f"{COMICVINE_BASE_URL}{path}", params=query, headers=COMICVINE_HEADERS, timeout=15)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=502, detail=f"Erro ao contatar a ComicVine API: {e}")


def normalize_cv_date(value: Optional[str]) -> Optional[str]:
    """ComicVine retorna 'YYYY-MM-DD 00:00:00' -> guardamos só 'YYYY-MM-DD'."""
    if not value:
        return None
    return value.strip()[:10] or None

# ==================== CONFIGURAÇÃO DO BANCO ====================

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    DATABASE_URL = "sqlite:///./hq_manager.db"
    print("⚠️  Usando SQLite local (desenvolvimento)")
    connect_args = {}
else:
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    print(f"✅ Conectando ao PostgreSQL (Railway)")
    print(f"📊 Database URL: {DATABASE_URL[:20]}...")
    connect_args = {
        "connect_timeout": 10,
        "options": "-c timezone=utc"
    }

try:
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args=connect_args,
        echo=False
    )
    with engine.connect() as conn:
        print("✅ Conexão com banco estabelecida com sucesso!")
except Exception as e:
    print(f"❌ ERRO ao conectar ao banco: {e}")
    raise

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# ==================== MODELOS DO BANCO ====================

class SeriesDB(Base):
    __tablename__ = "series"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(500), nullable=False, index=True)
    author = Column(String(200))
    publisher = Column(String(200))
    total_issues = Column(Integer, default=0)
    downloaded_issues = Column(Integer, default=0)
    read_issues = Column(Integer, default=0)
    is_completed = Column(Boolean, default=False)
    series_type = Column(String(50), default='em_andamento')
    cover_url = Column(Text)
    notes = Column(Text)
    date_added = Column(String(50), nullable=False)
    date_updated = Column(String(50))
    saga_editions = Column(Text)
    main_issues = Column(Integer, default=0)
    tie_in_issues = Column(Integer, default=0)
    year_start = Column(Integer)
    year_end = Column(Integer)
    comicvine_volume_id = Column(String(50))
    comicvine_synced_at = Column(String(50))
    issues = relationship("IssueDB", back_populates="series", cascade="all, delete-orphan")
    releases = relationship("ReleaseDB", back_populates="series", cascade="all, delete-orphan")


class IssueDB(Base):
    __tablename__ = "issues"
    id = Column(Integer, primary_key=True, index=True)
    series_id = Column(Integer, ForeignKey("series.id", ondelete="CASCADE"), nullable=False)
    issue_number = Column(Integer, nullable=False)
    title = Column(String(500))
    is_read = Column(Boolean, default=False)
    is_downloaded = Column(Boolean, default=True)
    date_added = Column(String(50), nullable=False)
    date_read = Column(String(50))
    series = relationship("SeriesDB", back_populates="issues")


class ReleaseDB(Base):
    """
    Calendário de lançamentos: metadados vindos da ComicVine sobre CADA edição
    (já publicada ou futura) de uma série vinculada. Independente da tabela
    'issues' (que controla o que o usuário já baixou/leu), para não afetar
    as contagens existentes de downloaded/read.
    """
    __tablename__ = "releases"
    id = Column(Integer, primary_key=True, index=True)
    series_id = Column(Integer, ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True)
    issue_number = Column(Integer, nullable=False)
    issue_title = Column(String(500))
    release_date = Column(String(20))  # 'YYYY-MM-DD'
    comicvine_issue_id = Column(String(50))
    cover_image_url = Column(Text)
    date_synced = Column(String(50))
    series = relationship("SeriesDB", back_populates="releases")


# ==================== MIGRATIONS AUTOMÁTICAS ====================

def run_migrations():
    is_sqlite = DATABASE_URL.startswith("sqlite")
    migrations = [
        ("series", "saga_editions", "TEXT"),
        ("series", "year_start",    "INTEGER"),
        ("series", "year_end",      "INTEGER"),
        ("series", "comicvine_volume_id", "VARCHAR(50)"),
        ("series", "comicvine_synced_at", "VARCHAR(50)"),
    ]
    with engine.connect() as conn:
        for table, column, col_type in migrations:
            try:
                if is_sqlite:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}"))
                else:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {col_type}"))
                conn.commit()
                print(f"✅ Migration: coluna '{column}' adicionada à tabela '{table}'")
            except Exception:
                pass


print("📝 Verificando tabelas...")
try:
    Base.metadata.create_all(bind=engine)
    run_migrations()
    print("✅ Tabelas e migrations OK!")
except Exception as e:
    print(f"⚠️ Erro nas migrations: {e}")


# ==================== MODELOS PYDANTIC ====================

class SeriesCreate(BaseModel):
    title: str
    author: Optional[str] = None
    publisher: Optional[str] = None
    total_issues: int = 0
    downloaded_issues: int = 0
    read_issues: int = 0
    is_completed: bool = False
    series_type: str = 'em_andamento'
    cover_url: Optional[str] = None
    notes: Optional[str] = None
    saga_editions: Optional[str] = None
    main_issues: int = 0
    tie_in_issues: int = 0
    year_start: Optional[int] = None
    year_end: Optional[int] = None


class SeriesUpdate(SeriesCreate):
    pass


class SeriesResponse(BaseModel):
    id: int
    title: str
    author: Optional[str]
    publisher: Optional[str]
    total_issues: int
    downloaded_issues: int
    read_issues: int
    is_completed: bool
    series_type: str
    cover_url: Optional[str]
    notes: Optional[str]
    saga_editions: Optional[str]
    status: str
    date_added: str
    date_updated: Optional[str]
    main_issues: int
    tie_in_issues: int
    year_start: Optional[int]
    year_end: Optional[int]
    comicvine_volume_id: Optional[str] = None
    comicvine_synced_at: Optional[str] = None

    class Config:
        from_attributes = True


class ComicVineLinkRequest(BaseModel):
    comicvine_volume_id: str


class ReleaseResponse(BaseModel):
    id: int
    series_id: int
    series_title: str
    series_cover_url: Optional[str]
    issue_number: int
    issue_title: Optional[str]
    release_date: Optional[str]
    cover_image_url: Optional[str]
    is_released: bool
    is_owned: bool

    class Config:
        from_attributes = True


class IssueCreate(BaseModel):
    issue_number: int
    title: Optional[str] = None
    is_read: bool = False


class IssueUpdate(BaseModel):
    is_read: bool


class BulkReadUpdate(BaseModel):
    is_read: bool


class BulkIssueCreate(BaseModel):
    total_issues: int
    read_issues: int = 0
    replace_existing: bool = True


class RangeIssueCreate(BaseModel):
    start_number: int
    end_number: int
    mark_as_read: bool = False


class IssueResponse(BaseModel):
    id: int
    series_id: int
    issue_number: int
    title: Optional[str]
    is_read: bool
    is_downloaded: bool
    date_added: str
    date_read: Optional[str]

    class Config:
        from_attributes = True


# ==================== LIFECYCLE ====================

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("🚀 Iniciando HQ Manager v4.0.0...")
    Base.metadata.create_all(bind=engine)
    run_migrations()
    print("✅ Banco pronto!")
    yield
    print("👋 Encerrando HQ Manager...")


# ==================== APLICAÇÃO ====================

app = FastAPI(
    title="HQ Manager API",
    description="API para gerenciamento de HQs",
    version="4.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================== DEPENDENCY ====================

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ==================== FUNÇÕES AUXILIARES ====================

def calculate_status(read_issues: int, total_issues: int) -> str:
    if read_issues == 0:
        return "para_ler"
    elif read_issues >= total_issues and total_issues > 0:
        return "concluida"
    else:
        return "lendo"


def series_to_response(series: SeriesDB, dl: int = None, rd: int = None) -> dict:
    if dl is not None:
        downloaded_issues = dl if dl > 0 else series.downloaded_issues
        read_issues       = rd if dl > 0 else series.read_issues
    else:
        downloaded_issues = series.downloaded_issues
        read_issues       = series.read_issues

    return {
        "id":               series.id,
        "title":            series.title,
        "author":           series.author,
        "publisher":        series.publisher,
        "total_issues":     series.total_issues,
        "downloaded_issues": downloaded_issues,
        "read_issues":      read_issues,
        "is_completed":     series.is_completed,
        "series_type":      series.series_type,
        "cover_url":        series.cover_url,
        "notes":            series.notes,
        "saga_editions":    series.saga_editions,
        "status":           calculate_status(read_issues, series.total_issues),
        "date_added":       series.date_added,
        "date_updated":     series.date_updated,
        "main_issues":      series.main_issues  or 0,
        "tie_in_issues":    series.tie_in_issues or 0,
        "year_start":       series.year_start,
        "year_end":         series.year_end,
        "comicvine_volume_id": series.comicvine_volume_id,
        "comicvine_synced_at": series.comicvine_synced_at,
    }


def get_issue_counts(db: Session, series_ids: list) -> dict:
    if not series_ids:
        return {}
    rows = db.query(
        IssueDB.series_id,
        func.count(IssueDB.id).label('dl'),
        func.sum(func.cast(IssueDB.is_read, Integer)).label('rd')
    ).filter(IssueDB.series_id.in_(series_ids)).group_by(IssueDB.series_id).all()
    return {r.series_id: (r.dl or 0, r.rd or 0) for r in rows}


# ==================== SERVIR ARQUIVOS ESTÁTICOS ====================

@app.get("/styles.css")
async def get_styles():
    try:
        with open("styles.css", "r", encoding="utf-8") as f:
            return Response(content=f.read(), media_type="text/css")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="CSS not found")


@app.get("/script.js")
async def get_script():
    try:
        with open("script.js", "r", encoding="utf-8") as f:
            return Response(content=f.read(), media_type="application/javascript")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="JS not found")


@app.get("/script-extensions.js")
async def get_script_extensions():
    try:
        with open("script-extensions.js", "r", encoding="utf-8") as f:
            return Response(content=f.read(), media_type="application/javascript")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="JS extensions not found")


# ==================== APPLE TOUCH ICON (PWA) ====================

@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
async def apple_touch_icon():
    """
    Gera o ícone 180x180 para iOS/Safari "Adicionar à Tela de Início".
    Usa Pillow para desenhar o ícone em memória, sem precisar de arquivo estático.
    """
    try:
        from PIL import Image, ImageDraw

        size   = 180
        radius = 38

        img  = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Fundo âmbar com cantos arredondados
        draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill="#d4860a")

        # Livro — três "páginas" empilhadas para dar profundidade
        draw.rounded_rectangle([28, 26, 84, 142], radius=6, fill="#e8dcc8")   # sombra/costas
        draw.rounded_rectangle([36, 26, 92, 142], radius=6, fill="#f5ede0")   # página do meio
        draw.rounded_rectangle([44, 26, 148, 142], radius=6, fill="#ffffff")  # página da frente

        # Lombada
        draw.rectangle([44, 26, 52, 142], fill="#ddd0ba")

        # Título (linha dourada grossa)
        draw.rounded_rectangle([62, 50, 134, 62], radius=4, fill="#d4860a")

        # Linhas de texto
        for i, y in enumerate([76, 88, 100, 112]):
            w = 130 if i % 2 == 0 else 118
            draw.rounded_rectangle([62, y, w, y + 6], radius=3, fill="#c8b89a")

        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        buf.seek(0)

        return Response(
            content=buf.read(),
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"}
        )

    except ImportError:
        # Pillow não instalado — retorna 404 com mensagem clara
        raise HTTPException(status_code=404, detail="Pillow não instalado. Adicione 'Pillow' ao requirements.txt")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== ENDPOINTS BASE ====================

@app.get("/")
async def root():
    return FileResponse("index.html")


@app.get("/api")
async def api_root():
    return {"message": "HQ Manager API", "version": "4.0.0", "status": "online"}


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


# ==================== SÉRIES ====================

@app.get("/series")
async def list_series(
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(1000, ge=1, le=1000),
    db: Session = Depends(get_db)
):
    try:
        query = db.query(SeriesDB)
        if search:
            pattern = f"%{search}%"
            query = query.filter(
                (SeriesDB.title.ilike(pattern)) |
                (SeriesDB.author.ilike(pattern)) |
                (SeriesDB.publisher.ilike(pattern))
            )
        series_list = query.order_by(SeriesDB.title).all()

        counts = get_issue_counts(db, [s.id for s in series_list])

        result = []
        for s in series_list:
            dl, rd = counts.get(s.id, (0, 0))
            d = series_to_response(s, dl=dl, rd=rd)
            if status and d["status"] != status:
                continue
            result.append(d)

        total_items = len(result)
        if search:
            start = (page - 1) * per_page
            paginated = result[start:start + per_page]
            return {
                "items": paginated,
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total_items": total_items,
                    "total_pages": max(1, -(-total_items // per_page))
                }
            }
        return {
            "items": result,
            "pagination": {
                "page": 1,
                "per_page": total_items,
                "total_items": total_items,
                "total_pages": 1
            }
        }
    except Exception as e:
        print(f"Erro ao listar séries: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/series/{series_id}")
async def get_series(series_id: int, db: Session = Depends(get_db)):
    try:
        series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not series:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        counts = get_issue_counts(db, [series_id])
        dl, rd = counts.get(series_id, (0, 0))
        return series_to_response(series, dl=dl, rd=rd)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/series")
async def create_series(series: SeriesCreate, db: Session = Depends(get_db)):
    try:
        db_series = SeriesDB(
            title=series.title,
            author=series.author,
            publisher=series.publisher,
            total_issues=series.total_issues,
            downloaded_issues=series.downloaded_issues,
            read_issues=series.read_issues,
            is_completed=series.is_completed,
            series_type=series.series_type,
            cover_url=series.cover_url,
            notes=series.notes,
            saga_editions=series.saga_editions,
            date_added=datetime.now().isoformat(),
            main_issues=series.main_issues,
            tie_in_issues=series.tie_in_issues,
            year_start=series.year_start,
            year_end=series.year_end,
        )
        db.add(db_series)
        db.commit()
        db.refresh(db_series)
        return series_to_response(db_series)
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/series/{series_id}")
async def update_series(series_id: int, series: SeriesUpdate, db: Session = Depends(get_db)):
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")

        db_s.title         = series.title
        db_s.author        = series.author
        db_s.publisher     = series.publisher
        db_s.total_issues  = series.total_issues
        db_s.is_completed  = series.is_completed
        db_s.series_type   = series.series_type
        db_s.cover_url     = series.cover_url
        db_s.notes         = series.notes
        db_s.saga_editions = series.saga_editions
        db_s.date_updated  = datetime.now().isoformat()
        db_s.main_issues   = series.main_issues
        db_s.tie_in_issues = series.tie_in_issues
        db_s.year_start    = series.year_start
        db_s.year_end      = series.year_end

        issue_count = db.query(func.count(IssueDB.id)).filter(IssueDB.series_id == series_id).scalar()
        if issue_count == 0:
            db_s.downloaded_issues = series.downloaded_issues
            db_s.read_issues       = series.read_issues

        db.commit()
        db.refresh(db_s)
        counts = get_issue_counts(db, [series_id])
        dl, rd = counts.get(series_id, (0, 0))
        return series_to_response(db_s, dl=dl, rd=rd)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/series/{series_id}")
async def delete_series(series_id: int, db: Session = Depends(get_db)):
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        db.delete(db_s)
        db.commit()
        return {"message": "Série deletada com sucesso"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# ==================== EDIÇÕES ====================

@app.get("/series/{series_id}/issues")
async def list_issues(series_id: int, db: Session = Depends(get_db)):
    try:
        issues = db.query(IssueDB).filter(
            IssueDB.series_id == series_id
        ).order_by(IssueDB.issue_number).all()
        return [
            {
                "id": i.id, "series_id": i.series_id,
                "issue_number": i.issue_number, "title": i.title,
                "is_read": i.is_read, "is_downloaded": i.is_downloaded,
                "date_added": i.date_added, "date_read": i.date_read
            } for i in issues
        ]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/series/{series_id}/issues")
async def create_issue(series_id: int, issue: IssueCreate, db: Session = Depends(get_db)):
    try:
        series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not series:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        now = datetime.now().isoformat()
        db_issue = IssueDB(
            series_id=series_id,
            issue_number=issue.issue_number,
            title=issue.title,
            is_read=issue.is_read,
            is_downloaded=True,
            date_added=now,
            date_read=now if issue.is_read else None
        )
        db.add(db_issue)
        db.commit()
        db.refresh(db_issue)
        return {
            "id": db_issue.id, "series_id": db_issue.series_id,
            "issue_number": db_issue.issue_number, "title": db_issue.title,
            "is_read": db_issue.is_read, "is_downloaded": db_issue.is_downloaded,
            "date_added": db_issue.date_added, "date_read": db_issue.date_read
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/series/{series_id}/issues/bulk")
async def bulk_sync_issues(series_id: int, data: BulkIssueCreate, db: Session = Depends(get_db)):
    try:
        series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not series:
            raise HTTPException(status_code=404, detail="Série não encontrada")

        if data.replace_existing:
            db.query(IssueDB).filter(IssueDB.series_id == series_id).delete()

        now = datetime.now().isoformat()
        new_issues = [
            IssueDB(
                series_id=series_id,
                issue_number=i,
                is_read=(i <= data.read_issues),
                is_downloaded=True,
                date_added=now,
                date_read=now if i <= data.read_issues else None
            )
            for i in range(1, data.total_issues + 1)
        ]
        db.bulk_save_objects(new_issues)
        db.commit()
        return {
            "message": f"{data.total_issues} edições sincronizadas",
            "total": data.total_issues,
            "read": data.read_issues
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/series/{series_id}/issues/range")
async def add_issues_by_range(series_id: int, data: RangeIssueCreate, db: Session = Depends(get_db)):
    """Adiciona edições por intervalo (ex: 957 até 1093)"""
    try:
        series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not series:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        
        if data.start_number > data.end_number:
            raise HTTPException(status_code=400, detail="Número inicial deve ser menor que o final")
        
        now = datetime.now().isoformat()
        added_count = 0
        
        for i in range(data.start_number, data.end_number + 1):
            # Verifica se já existe
            existing = db.query(IssueDB).filter(
                IssueDB.series_id == series_id,
                IssueDB.issue_number == i
            ).first()
            
            if not existing:
                new_issue = IssueDB(
                    series_id=series_id,
                    issue_number=i,
                    is_read=data.mark_as_read,
                    is_downloaded=False,   # intervalo entra como NÃO baixado (cinza)
                    date_added=now,
                    date_read=now if data.mark_as_read else None
                )
                db.add(new_issue)
                added_count += 1
        
        # Atualiza total_issues para refletir o maior número de edição existente
        # Isso garante que o frontend renderize até o número correto
        max_issue = db.query(func.max(IssueDB.issue_number)).filter(
            IssueDB.series_id == series_id
        ).scalar() or 0
        total_real = db.query(func.count(IssueDB.id)).filter(
            IssueDB.series_id == series_id
        ).scalar() or 0

        series.total_issues      = max_issue
        series.downloaded_issues = total_real
        series.date_updated      = datetime.now().isoformat()

        db.commit()
        return {
            "message": f"{added_count} edições adicionadas (#{data.start_number} a #{data.end_number})",
            "added_count": added_count,
            "range": f"{data.start_number}-{data.end_number}",
            "new_total": max_issue
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/series/{series_id}/issues/bulk-undownload")
async def bulk_mark_not_downloaded(series_id: int, db: Session = Depends(get_db)):
    """
    Marca TODAS as edições baixadas/lidas como não-baixadas (is_downloaded=False, is_read=False).
    NÃO deleta nenhum registro — apenas muda o status visual para cinza.
    """
    try:
        db.query(IssueDB).filter(IssueDB.series_id == series_id).update(
            {"is_downloaded": False, "is_read": False, "date_read": None},
            synchronize_session=False
        )
        db.commit()
        return {"message": "Todas as edições marcadas como não baixadas"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/series/{series_id}/issues/bulk-read")
async def bulk_update_read(series_id: int, data: BulkReadUpdate, db: Session = Depends(get_db)):
    try:
        now = datetime.now().isoformat() if data.is_read else None
        db.query(IssueDB).filter(IssueDB.series_id == series_id).update(
            {"is_read": data.is_read, "date_read": now},
            synchronize_session=False
        )
        db.commit()
        return {"message": "Edições atualizadas", "is_read": data.is_read}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/series/{series_id}/issues")
async def delete_all_issues(series_id: int, db: Session = Depends(get_db)):
    """Apaga TODAS as edições do banco E zera total_issues (remove os cinzas do frontend)."""
    try:
        series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not series:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        deleted = db.query(IssueDB).filter(IssueDB.series_id == series_id).delete()
        series.total_issues      = 0
        series.downloaded_issues = 0
        series.read_issues       = 0
        series.date_updated      = datetime.now().isoformat()
        db.commit()
        return {"message": f"{deleted} edicoes deletadas, total zerado"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/series/{series_id}/issues/phantom/{issue_number}")
async def delete_phantom_issue(series_id: int, issue_number: int, db: Session = Depends(get_db)):
    """Deleta edicao fantasma (cinza) — decrementa total_issues. Se existir no banco, remove tambem."""
    try:
        series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not series:
            raise HTTPException(status_code=404, detail="Serie nao encontrada")
        real = db.query(IssueDB).filter(
            IssueDB.series_id == series_id,
            IssueDB.issue_number == issue_number
        ).first()
        if real:
            db.delete(real)
        if series.total_issues > 0:
            series.total_issues -= 1
        series.date_updated = datetime.now().isoformat()
        db.commit()
        return {"message": f"Edicao #{issue_number} removida", "new_total": series.total_issues}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/issues/{issue_id}")
async def update_issue(issue_id: int, issue_update: IssueUpdate, db: Session = Depends(get_db)):
    try:
        db_issue = db.query(IssueDB).filter(IssueDB.id == issue_id).first()
        if not db_issue:
            raise HTTPException(status_code=404, detail="Edição não encontrada")
        db_issue.is_read  = issue_update.is_read
        db_issue.date_read = datetime.now().isoformat() if issue_update.is_read else None
        db.commit()
        db.refresh(db_issue)
        return {
            "id": db_issue.id, "series_id": db_issue.series_id,
            "issue_number": db_issue.issue_number, "title": db_issue.title,
            "is_read": db_issue.is_read, "is_downloaded": db_issue.is_downloaded,
            "date_added": db_issue.date_added, "date_read": db_issue.date_read
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/series/{series_id}/issues/{issue_id}")
async def patch_issue_read_status(
    series_id: int, issue_id: int, update_data: dict, db: Session = Depends(get_db)
):
    try:
        db_issue = db.query(IssueDB).filter(
            IssueDB.id == issue_id, IssueDB.series_id == series_id
        ).first()
        if not db_issue:
            raise HTTPException(status_code=404, detail="Edição não encontrada")
        if "is_downloaded" in update_data:
            db_issue.is_downloaded = update_data["is_downloaded"]
        if "is_read" in update_data:
            db_issue.is_read   = update_data["is_read"]
            db_issue.date_read = datetime.now().isoformat() if update_data["is_read"] else None
        db.commit()
        db.refresh(db_issue)
        return {
            "id": db_issue.id, "series_id": db_issue.series_id,
            "issue_number": db_issue.issue_number, "title": db_issue.title,
            "is_read": db_issue.is_read, "is_downloaded": db_issue.is_downloaded,
            "date_added": db_issue.date_added, "date_read": db_issue.date_read
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/series/{series_id}/issues/not-downloaded")
async def delete_not_downloaded_issues(series_id: int, db: Session = Depends(get_db)):
    """
    Deleta edições não baixadas de uma série.

    As edições "cinzas" no frontend são FANTASMAS — geradas pelo frontend para
    cada número de 1 até total_issues que não existe no banco. O backend não as
    conhece, então simplesmente deletar registros com is_downloaded=False retorna 0.

    A correção real: além de deletar registros marcados como não-baixados,
    atualiza total_issues para bater com o número de registros que realmente
    existem no banco, fazendo os fantasmas sumirem do frontend.
    """
    try:
        db_series = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_series:
            raise HTTPException(status_code=404, detail="Série não encontrada")

        total_antes = db_series.total_issues

        # 1. Deleta registros reais marcados como não-baixados
        deleted_count = db.query(IssueDB).filter(
            IssueDB.series_id == series_id,
            IssueDB.is_downloaded == False
        ).delete(synchronize_session=False)

        # 2. Conta quantas edições realmente existem no banco agora
        remaining = db.query(func.count(IssueDB.id)).filter(
            IssueDB.series_id == series_id
        ).scalar() or 0

        # 3. Calcula os fantasmas: total_issues - registros existentes no banco
        fantasmas = max(0, total_antes - remaining - deleted_count)

        # 4. Atualiza total_issues para = registros reais no banco
        #    Isso faz os placeholders cinzas sumirem do frontend
        db_series.total_issues = remaining
        db_series.date_updated = datetime.now().isoformat()

        db.commit()

        total_removidos = deleted_count + fantasmas
        return {
            "message": f"{total_removidos} edições não baixadas foram removidas",
            "deleted_count": total_removidos,
            "db_deleted": deleted_count,
            "phantoms_removed": fantasmas,
            "new_total": remaining
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/series/{series_id}/issues/{issue_id}")
async def delete_issue(series_id: int, issue_id: int, db: Session = Depends(get_db)):
    try:
        db_issue = db.query(IssueDB).filter(
            IssueDB.id == issue_id, IssueDB.series_id == series_id
        ).first()
        if not db_issue:
            raise HTTPException(status_code=404, detail="Edição não encontrada")
        db.delete(db_issue)
        db.commit()
        return {"message": "Edição deletada com sucesso"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# ==================== COMICVINE / CALENDÁRIO DE LANÇAMENTOS ====================

def release_to_response(r: ReleaseDB, owned_set: set) -> dict:
    today = date.today().isoformat()
    return {
        "id": r.id,
        "series_id": r.series_id,
        "series_title": r.series.title if r.series else "",
        "series_cover_url": r.series.cover_url if r.series else None,
        "issue_number": r.issue_number,
        "issue_title": r.issue_title,
        "release_date": r.release_date,
        "cover_image_url": r.cover_image_url,
        "is_released": bool(r.release_date and r.release_date <= today),
        "is_owned": (r.series_id, r.issue_number) in owned_set,
    }


def get_owned_set(db: Session, series_ids: list) -> set:
    """Conjunto de (series_id, issue_number) que o usuário já marcou como baixada."""
    if not series_ids:
        return set()
    rows = db.query(IssueDB.series_id, IssueDB.issue_number).filter(
        IssueDB.series_id.in_(series_ids), IssueDB.is_downloaded == True
    ).all()
    return {(r.series_id, r.issue_number) for r in rows}


@app.get("/comicvine/search")
async def comicvine_search(query: str = Query(..., min_length=2)):
    """Busca séries (volumes) na ComicVine por título, para vincular a uma HQ."""
    try:
        data = comicvine_get("/search/", {
            "query": query,
            "resources": "volume",
            "field_list": "id,name,publisher,start_year,count_of_issues,image",
            "limit": 15,
        })
        results = []
        for v in data.get("results", []):
            results.append({
                "comicvine_volume_id": str(v.get("id")),
                "name": v.get("name"),
                "publisher": (v.get("publisher") or {}).get("name"),
                "start_year": v.get("start_year"),
                "count_of_issues": v.get("count_of_issues"),
                "image_url": (v.get("image") or {}).get("small_url"),
            })
        return {"results": results}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/series/{series_id}/comicvine-link")
async def comicvine_link(series_id: int, link: ComicVineLinkRequest, db: Session = Depends(get_db)):
    """Vincula uma série da estante a um volume da ComicVine."""
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        db_s.comicvine_volume_id = link.comicvine_volume_id
        db.commit()
        db.refresh(db_s)
        return series_to_response(db_s)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/series/{series_id}/comicvine-link")
async def comicvine_unlink(series_id: int, db: Session = Depends(get_db)):
    """Remove o vínculo com a ComicVine (mantém as datas já sincronizadas)."""
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        db_s.comicvine_volume_id = None
        db.commit()
        return {"message": "Vínculo removido"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/series/{series_id}/sync-releases")
async def sync_releases(series_id: int, db: Session = Depends(get_db)):
    """
    Busca na ComicVine todas as edições (lançadas e futuras) do volume
    vinculado a esta série e atualiza o calendário de lançamentos local.
    """
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        if not db_s.comicvine_volume_id:
            raise HTTPException(status_code=400, detail="Esta série ainda não está vinculada a um volume da ComicVine")

        volume_id = db_s.comicvine_volume_id
        all_issues = []
        offset = 0
        limit = 100
        max_pages = 10  # segurança: até 1000 edições por série

        for _ in range(max_pages):
            data = comicvine_get("/issues/", {
                "filter": f"volume:{volume_id}",
                "field_list": "id,issue_number,name,store_date,cover_date",
                "sort": "issue_number:asc",
                "limit": limit,
                "offset": offset,
            })
            page_results = data.get("results", [])
            all_issues.extend(page_results)
            total = data.get("number_of_total_results", 0)
            offset += limit
            if offset >= total or not page_results:
                break

        # Substitui o calendário existente desta série pelos dados frescos
        db.query(ReleaseDB).filter(ReleaseDB.series_id == series_id).delete()

        now = datetime.now().isoformat()
        created = 0
        for cv_issue in all_issues:
            try:
                issue_number = int(float(cv_issue.get("issue_number") or 0))
            except (ValueError, TypeError):
                continue
            release_date = normalize_cv_date(cv_issue.get("store_date")) or normalize_cv_date(cv_issue.get("cover_date"))
            db.add(ReleaseDB(
                series_id=series_id,
                issue_number=issue_number,
                issue_title=cv_issue.get("name"),
                release_date=release_date,
                comicvine_issue_id=str(cv_issue.get("id")),
                date_synced=now,
            ))
            created += 1

        db_s.comicvine_synced_at = now

        # Adiciona automaticamente, como "não baixadas" (cinza), as edições que
        # já foram lançadas (release_date <= hoje) mas que o usuário ainda não
        # tem na sua lista de edições. Não mexe nas que já existem (baixadas ou não).
        today = date.today().isoformat()
        existing_numbers = {
            n for (n,) in db.query(IssueDB.issue_number)
            .filter(IssueDB.series_id == series_id).all()
        }
        missing_added = 0
        for cv_issue in all_issues:
            try:
                issue_number = int(float(cv_issue.get("issue_number") or 0))
            except (ValueError, TypeError):
                continue
            release_date = normalize_cv_date(cv_issue.get("store_date")) or normalize_cv_date(cv_issue.get("cover_date"))
            if not release_date or release_date > today:
                continue  # ainda não lançada
            if issue_number in existing_numbers:
                continue  # usuário já tem essa edição na lista
            db.add(IssueDB(
                series_id=series_id,
                issue_number=issue_number,
                title=cv_issue.get("name"),
                is_read=False,
                is_downloaded=False,
                date_added=now,
            ))
            existing_numbers.add(issue_number)
            missing_added += 1

        # Recalcula total_issues / downloaded_issues com base nos registros reais
        max_issue = db.query(func.max(IssueDB.issue_number)).filter(
            IssueDB.series_id == series_id
        ).scalar() or 0
        total_real = db.query(func.count(IssueDB.id)).filter(
            IssueDB.series_id == series_id
        ).scalar() or 0
        db_s.total_issues = max(db_s.total_issues or 0, max_issue)
        db_s.downloaded_issues = total_real
        db_s.date_updated = now

        db.commit()

        upcoming = db.query(func.count(ReleaseDB.id)).filter(
            ReleaseDB.series_id == series_id, ReleaseDB.release_date >= today
        ).scalar() or 0
        released = created - upcoming

        return {
            "message": "Sincronização concluída",
            "total_synced": created,
            "released": released,
            "upcoming": upcoming,
            "missing_issues_added": missing_added,
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/series/{series_id}/releases")
async def get_series_releases(series_id: int, db: Session = Depends(get_db)):
    """Calendário de lançamentos (passados e futuros) de uma série específica."""
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")

        releases = db.query(ReleaseDB).filter(ReleaseDB.series_id == series_id) \
            .order_by(ReleaseDB.issue_number.asc()).all()
        owned_set = get_owned_set(db, [series_id])

        return {
            "linked": bool(db_s.comicvine_volume_id),
            "comicvine_volume_id": db_s.comicvine_volume_id,
            "synced_at": db_s.comicvine_synced_at,
            "releases": [release_to_response(r, owned_set) for r in releases],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/releases")
async def list_all_releases(
    days_ahead: int = Query(90, ge=1, le=365),
    days_behind: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db)
):
    """
    Calendário de lançamentos global (estilo apps de séries/filmes):
    o que já saiu recentemente e o que ainda vai sair, de todas as séries vinculadas.
    """
    try:
        from datetime import timedelta
        today = date.today()
        min_date = (today - timedelta(days=days_behind)).isoformat()
        max_date = (today + timedelta(days=days_ahead)).isoformat()
        today_str = today.isoformat()

        rows = db.query(ReleaseDB).join(SeriesDB, ReleaseDB.series_id == SeriesDB.id).filter(
            ReleaseDB.release_date.isnot(None),
            ReleaseDB.release_date >= min_date,
            ReleaseDB.release_date <= max_date,
        ).order_by(ReleaseDB.release_date.asc()).all()

        series_ids = list({r.series_id for r in rows})
        owned_set = get_owned_set(db, series_ids)

        upcoming = []
        recent = []
        for r in rows:
            item = release_to_response(r, owned_set)
            if r.release_date >= today_str:
                upcoming.append(item)
            else:
                recent.append(item)

        recent.sort(key=lambda x: x["release_date"], reverse=True)

        return {"upcoming": upcoming, "recent_released": recent}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== ESTATÍSTICAS ====================

@app.get("/stats")
async def get_stats(db: Session = Depends(get_db)):
    try:
        total    = db.query(func.count(SeriesDB.id)).scalar() or 0
        para_ler = db.query(func.count(SeriesDB.id)).filter(SeriesDB.read_issues == 0).scalar() or 0
        lendo    = db.query(func.count(SeriesDB.id)).filter(
            SeriesDB.read_issues > 0,
            SeriesDB.read_issues < SeriesDB.total_issues
        ).scalar() or 0
        concluida = db.query(func.count(SeriesDB.id)).filter(
            SeriesDB.read_issues >= SeriesDB.total_issues,
            SeriesDB.total_issues > 0
        ).scalar() or 0
        sagas = db.query(func.count(SeriesDB.id)).filter(
            SeriesDB.series_type == 'saga'
        ).scalar() or 0

        return {
            "total":    total,
            "para_ler": para_ler,
            "lendo":    lendo,
            "concluida": concluida,
            "concluidas": concluida,
            "sagas":    sagas
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== RECALCULAR TUDO ====================

@app.post("/recalculate-all")
async def recalculate_all(db: Session = Depends(get_db)):
    try:
        all_series = db.query(SeriesDB).all()
        counts = get_issue_counts(db, [s.id for s in all_series])
        recalculated_count = 0
        unchanged_count    = 0

        for series in all_series:
            dl, rd = counts.get(series.id, (0, 0))
            if dl > 0:
                if series.downloaded_issues != dl or series.read_issues != rd:
                    series.downloaded_issues = dl
                    series.read_issues       = rd
                    series.date_updated      = datetime.now().isoformat()
                    recalculated_count += 1
            else:
                unchanged_count += 1

        db.commit()
        return {
            "message":      "Recálculo concluído",
            "recalculated": recalculated_count,
            "unchanged":    unchanged_count,
            "total":        len(all_series),
            "errors":       0
        }
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# ==================== EXPORTAÇÃO ====================

@app.get("/export")
async def export_data(db: Session = Depends(get_db)):
    try:
        series_list = db.query(SeriesDB).order_by(SeriesDB.title).all()
        counts = get_issue_counts(db, [s.id for s in series_list])

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "id", "title", "author", "publisher", "series_type",
            "total_issues", "downloaded_issues", "read_issues",
            "is_completed", "year_start", "year_end",
            "cover_url", "notes", "saga_editions",
            "main_issues", "tie_in_issues", "date_added", "date_updated"
        ])
        for s in series_list:
            dl, rd = counts.get(s.id, (0, 0))
            downloaded = dl if dl > 0 else s.downloaded_issues
            read       = rd if dl > 0 else s.read_issues
            writer.writerow([
                s.id, s.title, s.author or "", s.publisher or "",
                s.series_type, s.total_issues, downloaded, read,
                s.is_completed, s.year_start or "", s.year_end or "",
                s.cover_url or "", s.notes or "", s.saga_editions or "",
                s.main_issues or 0, s.tie_in_issues or 0,
                s.date_added, s.date_updated or ""
            ])

        output.seek(0)
        filename = f"hq_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== IMPORTAÇÃO ====================

@app.post("/import")
async def import_data(file: UploadFile = File(...), db: Session = Depends(get_db)):
    try:
        content = await file.read()
        filename = file.filename.lower()

        rows = []
        if filename.endswith(".csv"):
            text_content = content.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text_content))
            rows = list(reader)
        elif filename.endswith((".xlsx", ".xls")):
            try:
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(content))
                ws = wb.active
                headers = [str(cell.value or "").strip() for cell in ws[1]]
                for row in ws.iter_rows(min_row=2, values_only=True):
                    rows.append(dict(zip(headers, row)))
            except ImportError:
                raise HTTPException(status_code=400, detail="openpyxl não disponível para leitura de XLSX")
        else:
            raise HTTPException(status_code=400, detail="Formato inválido. Use CSV ou XLSX.")

        created = 0
        skipped = 0
        errors  = 0
        now     = datetime.now().isoformat()

        for row in rows:
            title = str(row.get("title", "") or row.get("Título", "") or row.get("titulo", "")).strip()
            if not title:
                skipped += 1
                continue
            try:
                def _int(v, default=0):
                    try: return int(v or default)
                    except: return default
                def _bool(v):
                    return str(v).lower() in ("true", "1", "sim", "yes")

                db_s = SeriesDB(
                    title=title,
                    author=str(row.get("author") or row.get("autor") or "").strip() or None,
                    publisher=str(row.get("publisher") or row.get("editora") or "").strip() or None,
                    series_type=str(row.get("series_type") or row.get("tipo") or "em_andamento").strip(),
                    total_issues=_int(row.get("total_issues") or row.get("total")),
                    downloaded_issues=_int(row.get("downloaded_issues") or row.get("baixadas")),
                    read_issues=_int(row.get("read_issues") or row.get("lidas")),
                    is_completed=_bool(row.get("is_completed") or row.get("finalizada")),
                    year_start=_int(row.get("year_start"), None) or None,
                    year_end=_int(row.get("year_end"), None) or None,
                    cover_url=str(row.get("cover_url") or "").strip() or None,
                    notes=str(row.get("notes") or row.get("notas") or "").strip() or None,
                    saga_editions=str(row.get("saga_editions") or "").strip() or None,
                    main_issues=_int(row.get("main_issues")),
                    tie_in_issues=_int(row.get("tie_in_issues")),
                    date_added=now,
                )
                db.add(db_s)
                created += 1
            except Exception as row_err:
                print(f"Erro na linha '{title}': {row_err}")
                errors += 1

        db.commit()
        return {
            "message": f"Importação concluída",
            "created": created,
            "skipped": skipped,
            "errors":  errors
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# ==================== RESTORE SAGA ====================

@app.post("/series/{series_id}/restore-saga-values")
async def restore_saga_values(series_id: int, saga_data: dict, db: Session = Depends(get_db)):
    try:
        db_s = db.query(SeriesDB).filter(SeriesDB.id == series_id).first()
        if not db_s:
            raise HTTPException(status_code=404, detail="Série não encontrada")
        if db_s.series_type != 'saga':
            raise HTTPException(status_code=400, detail="Esta série não é uma saga")
        if "main_issues" in saga_data:
            db_s.main_issues = saga_data["main_issues"]
        if "tie_in_issues" in saga_data:
            db_s.tie_in_issues = saga_data["tie_in_issues"]
        db_s.date_updated = datetime.now().isoformat()
        db.commit()
        db.refresh(db_s)
        return series_to_response(db_s)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# ==================== MAIN ====================

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    print("=" * 70)
    print("HQ MANAGER API v4.0.0")
    print("=" * 70)
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
