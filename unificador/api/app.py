from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from ..config import Config
from ..logging_config import configure_logging
from .schemas import MergeRequest
from .service import (
    AllDownloadsFailedError,
    NoUrlsError,
    merge_documents,
)

log = logging.getLogger(__name__)

_EXPOSED_HEADERS = [
    "Content-Disposition",
    "X-Total-Files",
    "X-Downloaded",
    "X-Failed",
    "X-Pages",
    "X-Failures",
]


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    configure_logging(verbosity=1, errors_log=Config().errors_log)
    log.info("API do unificador iniciada")
    yield
    log.info("API do unificador encerrada")


app = FastAPI(
    title="Unificador de PDFs",
    description=(
        "Recebe a estrutura de arquivos da plataforma, baixa todos os "
        "documentos e devolve um único PDF normalizado em A4."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=_EXPOSED_HEADERS,
)


@app.get("/health", tags=["infra"], summary="Verificação de saúde")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/merge",
    tags=["pdf"],
    summary="Baixa e unifica os documentos em um único PDF",
    responses={
        200: {
            "content": {"application/pdf": {}},
            "description": "PDF unificado pronto para download.",
        },
        400: {"description": "Payload inválido."},
        502: {"description": "Falha ao baixar os documentos."},
    },
)
def merge(
    request: MergeRequest,
    strict: bool = Query(
        False,
        description="Se verdadeiro, retorna 502 caso qualquer download falhe.",
    ),
) -> Response:
    """Endpoint principal: recebe `document`, `name` e `files` e devolve o PDF.

    Por padrão o PDF é gerado mesmo que algumas URLs falhem — os erros são
    reportados nos cabeçalhos `X-Failed`/`X-Failures`. Use `?strict=true`
    para exigir que todos os downloads tenham sucesso.
    """
    config = Config()
    try:
        result = merge_documents(request, config)
    except NoUrlsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AllDownloadsFailedError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - converte falha inesperada em 500
        log.exception("erro inesperado ao unificar documentos")
        raise HTTPException(
            status_code=500, detail=f"erro interno ao gerar o PDF: {exc}"
        ) from exc

    if strict and result.failed:
        raise HTTPException(
            status_code=502,
            detail={
                "message": f"{result.failed} download(s) falharam",
                "failures": result.failures,
            },
        )

    headers = {
        "Content-Disposition": f'attachment; filename="{result.filename}"',
        "X-Total-Files": str(result.total_files),
        "X-Downloaded": str(result.downloaded),
        "X-Failed": str(result.failed),
        "X-Pages": str(result.pages),
    }
    if result.failures:
        log.warning(
            "%d download(s) falharam; PDF gerado com %d arquivo(s)",
            result.failed, result.downloaded,
        )
        # JSON em ASCII (uma linha) -> seguro como valor de cabeçalho HTTP.
        headers["X-Failures"] = json.dumps(result.failures, ensure_ascii=True)

    return Response(
        content=result.pdf_bytes,
        media_type="application/pdf",
        headers=headers,
    )
