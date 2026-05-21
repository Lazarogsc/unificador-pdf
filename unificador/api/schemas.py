from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

_URL_PREFIXES = ("http://", "https://")


class MergeRequest(BaseModel):
    """Payload que espelha a estrutura da API original da plataforma.

    ``files`` mapeia o nome da categoria para a lista de URLs. A ordem das
    categorias e a ordem das URLs dentro de cada categoria são preservadas e
    definem a ordem das páginas no PDF final.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "document": "011.390.123-20",
                "name": "JOAO SOUSA LOPES",
                "files": {
                    "process_cover": [
                        "https://plataforma-web-fomento.s3.amazonaws.com/617090/exemplo.pdf"
                    ],
                    "identification_files": [
                        "https://plataforma-web-fomento.s3.amazonaws.com/606147/rg.pdf",
                        "https://plataforma-web-fomento.s3.amazonaws.com/606158/certidao.pdf",
                    ],
                },
            }
        }
    )

    document: str = Field(..., description="CPF/CNPJ do proponente.")
    name: str = Field(..., description="Nome do proponente.")
    files: dict[str, list[str]] = Field(
        ...,
        description="Categoria de documento -> lista de URLs, na ordem da mesclagem.",
    )

    @field_validator("document", "name")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("campo obrigatório e não pode ser vazio")
        return value

    @field_validator("files")
    @classmethod
    def _validate_files(cls, files: dict[str, list[str]]) -> dict[str, list[str]]:
        if not files:
            raise ValueError("'files' não pode ser vazio")

        cleaned: dict[str, list[str]] = {}
        for category, urls in files.items():
            valid: list[str] = []
            for url in urls:
                normalized = url.strip()
                if not normalized:
                    continue
                if not normalized.lower().startswith(_URL_PREFIXES):
                    raise ValueError(
                        f"URL inválida na categoria '{category}': {url!r}"
                    )
                valid.append(normalized)
            cleaned[category] = valid

        if not any(cleaned.values()):
            raise ValueError("nenhuma URL válida encontrada em 'files'")
        return cleaned


class FailedFile(BaseModel):
    category: str
    url: str
    error: str
