# Unificador — Documentação Técnica

> Pipeline em lote para limpar listas de URLs, baixar conteúdos remotos (PDFs/imagens), normalizá-los em A4 e mesclá-los em um único PDF por proposta.

**Versão:** 1.0.0
**Linguagem:** Python ≥ 3.10
**Tipo:** CLI + biblioteca importável

---

## Sumário

1. [Visão Geral](#1-visão-geral)
2. [Arquitetura](#2-arquitetura)
3. [Fluxo de Execução](#3-fluxo-de-execução)
4. [Módulos](#4-módulos)
    - [4.1 `config.py` — Configuração imutável](#41-configpy--configuração-imutável)
    - [4.2 `errors.py` — Hierarquia de exceções](#42-errorspy--hierarquia-de-exceções)
    - [4.3 `logging_config.py` — Bootstrap de logs](#43-logging_configpy--bootstrap-de-logs)
    - [4.4 `links.py` — Extração e deduplicação de URLs](#44-linkspy--extração-e-deduplicação-de-urls)
    - [4.5 `http.py` — Sessão HTTP resiliente](#45-httppy--sessão-http-resiliente)
    - [4.6 `downloader.py` — Download paralelo com streaming](#46-downloaderpy--download-paralelo-com-streaming)
    - [4.7 `images.py` — Normalização para A4](#47-imagespy--normalização-para-a4)
    - [4.8 `pdfs.py` — Merge e ajuste de páginas](#48-pdfspy--merge-e-ajuste-de-páginas)
    - [4.9 `pipeline.py` — Orquestração](#49-pipelinepy--orquestração)
    - [4.10 `cli.py` — Interface de linha de comando](#410-clipy--interface-de-linha-de-comando)
5. [Decisões de Design](#5-decisões-de-design)
6. [Concorrência e Performance](#6-concorrência-e-performance)
7. [Tratamento de Erros](#7-tratamento-de-erros)
8. [Modelo de Configuração](#8-modelo-de-configuração)
9. [Execução](#9-execução)
10. [Estrutura de Diretórios em Runtime](#10-estrutura-de-diretórios-em-runtime)
11. [Extensibilidade](#11-extensibilidade)
12. [Limitações Conhecidas](#12-limitações-conhecidas)

---

## 1. Visão Geral

O `unificador` resolve um problema operacional recorrente: dada uma série de **propostas** representadas por arquivos `.txt` contendo URLs avulsos (PDFs e imagens espalhadas em servidores diferentes), o sistema produz **um único PDF A4 por proposta**, contendo todo o material baixado, normalizado e paginado de forma consistente.

A unidade de trabalho é a **proposta**: cada `.txt` em [propostas/](propostas/) gera um `.pdf` correspondente em [pdfs_finais/](pdfs_finais/). O processamento é **idempotente** — propostas já produzidas são puladas, salvo se `--force` for passado.

### Características-chave

| Característica | Implementação |
|---|---|
| Concorrência | `ThreadPoolExecutor` (I/O-bound) com pool ajustável |
| Resiliência HTTP | `urllib3.Retry` + `HTTPAdapter` com backoff exponencial e respeito a `Retry-After` |
| Streaming | Download em chunks de 64KB com guard contra arquivos maiores que `max_download_bytes` |
| Idempotência | Existência de arquivo final → skip; uso de `.part` temporário + `replace()` atômico |
| Normalização | Imagens reorientadas via EXIF, redimensionadas e centradas em canvas A4 |
| PDFs heterogêneos | Páginas não-A4 são escaladas + transladadas via `Transformation` (mantém aspect ratio) |
| Logs | Dual-sink (console com nível ajustável + arquivo `WARNING+`) |

---

## 2. Arquitetura

```
┌────────────────────────────────────────────────────────────────────┐
│                              CLI (cli.py)                          │
│   argparse → Config (override pattern) → configure_logging()       │
└──────────────────────────────┬─────────────────────────────────────┘
                               ▼
┌────────────────────────────────────────────────────────────────────┐
│                     Pipeline (pipeline.py)                         │
│  discover_propostas() → for each .txt → process_proposta()         │
└─────┬──────────────────┬─────────────────┬─────────────────┬───────┘
      ▼                  ▼                 ▼                 ▼
┌──────────┐     ┌──────────────┐   ┌────────────┐   ┌──────────────┐
│ links.py │ ──▶ │ downloader.py│──▶│ images.py  │──▶│   pdfs.py    │
│          │     │              │   │            │   │              │
│  regex + │     │ ThreadPool + │   │ PIL +      │   │ pypdf +      │
│  dedup   │     │ requests +   │   │ EXIF +     │   │ Transform.   │
│          │     │ Retry/Backoff│   │ canvas A4  │   │ + merge      │
└──────────┘     └──────────────┘   └────────────┘   └──────────────┘
                        ▲
                        │ usa
                ┌───────┴────────┐
                │    http.py     │
                │ build_session()│
                └────────────────┘
```

A arquitetura é **funcional-com-dataclasses**: módulos expõem funções puras (ou quase puras — efeitos colaterais são restritos a I/O explícito) que recebem um `Config` imutável e retornam dataclasses frozen (`DownloadResult`, `PropostaResult`). Não há classes de domínio com estado, nem singletons, nem configuração global mutável.

**Princípios aplicados:**
- **Separation of concerns**: cada módulo tem uma responsabilidade única e fronteiras de I/O claras.
- **Composition over inheritance**: a única hierarquia é a de exceções; tudo o mais é função + dataclass.
- **Configuration as data**: `Config` é um `@dataclass(frozen=True)` propagado por parâmetro — nada de variáveis globais.
- **Fail soft per item, fail loud per batch**: uma URL ruim não derruba a proposta; uma proposta ruim não derruba o batch — mas o exit code reflete a verdade.

---

## 3. Fluxo de Execução

```
┌─ Usuário invoca: python -m unificador [args]
│
├─ cli.main()
│   ├─ _parse_args(argv)              → argparse.Namespace
│   ├─ _build_config(args)            → Config (com overrides)
│   ├─ configure_logging(...)         → handlers de console + arquivo
│   ├─ (opcional) shutil.rmtree(tmp_dir) se --clean-tmp
│   └─ run_batch(config, only=...)    → list[PropostaResult]
│
├─ pipeline.run_batch()
│   ├─ discover_propostas()           → lista de Path
│   └─ para cada .txt → process_proposta()
│
├─ pipeline.process_proposta()
│   ├─ se output existe e not force   → skip
│   ├─ links.write_clean_links()      → extrai e deduplica URLs
│   ├─ downloader.download_all()      → baixa em paralelo
│   │   ├─ http.build_session()       → Session + Retry adapter
│   │   └─ ThreadPoolExecutor         → N workers
│   ├─ pdfs.build_unified_pdf()       → merge + normalize A4
│   │   └─ images.image_to_pdf_bytes()→ para cada imagem
│   └─ retorna PropostaResult
│
└─ cli.main() (final)
    ├─ loga sumário (ok / skipped / failed)
    ├─ (opcional) limpa tmp/ se sucesso e not keep_tmp
    └─ exit code: 0 (sucesso) | 1 (falhas) | 2 (nada processado)
```

---

## 4. Módulos

### 4.1 [`config.py`](unificador/config.py) — Configuração imutável

Define as **constantes geométricas** (dimensões A4 em pixels e pontos PostScript), os **conjuntos de extensões aceitas** e o `dataclass(frozen=True)` que carrega toda a configuração de runtime.

```python
A4_WIDTH_PX  = 1654         # 8.27" × 200 dpi
A4_HEIGHT_PX = 2339         # 11.69" × 200 dpi
A4_WIDTH_PT  = 595.276      # PDF user units (1pt = 1/72")
A4_HEIGHT_PT = 841.890
A4_TOLERANCE_PT = 1.0       # margem para considerar uma página "já A4"
```

**Por que duas unidades?** Imagens são manipuladas em pixels via PIL (operações raster), enquanto PDFs operam em **pontos** (PostScript points). A `A4_TOLERANCE_PT` evita falsos negativos por arredondamento ao detectar páginas já A4.

#### `Config`

`frozen=True` garante que a configuração nunca é mutada após criada. Para variações controladas, usa-se [`with_overrides()`](unificador/config.py#L44-L45), que delega ao `dataclasses.replace` — um **pattern funcional** (com lentes/atualização imutável) que evita os perigos de `Config` mutável compartilhado entre threads.

```python
@dataclass(frozen=True)
class Config:
    ...
    @property
    def downloads_dir(self) -> Path:
        return self.tmp_dir / "downloads"
```

Propriedades derivadas (`downloads_dir`, `clean_links_dir`) são **funções de `tmp_dir`**, então mover o diretório temporário move tudo abaixo dele — sem campo redundante para sair de sincronia.

---

### 4.2 [`errors.py`](unificador/errors.py) — Hierarquia de exceções

```
UnificadorError                ← raiz do domínio
├── DownloadError              ← carrega url e status HTTP
├── ImageConversionError
└── PdfBuildError
```

A raiz `UnificadorError` permite o padrão **catch-by-domain** em integrações futuras (`except UnificadorError: ...`), separando falhas do domínio de erros sistêmicos (rede, disco) que escalam.

`DownloadError` carrega contexto **estruturado** (URL, status code) — útil para retry decisions e telemetria.

---

### 4.3 [`logging_config.py`](unificador/logging_config.py) — Bootstrap de logs

Configura **dois sinks**:

| Sink | Nível | Formato |
|---|---|---|
| `stderr` (console) | `WARNING` / `INFO` / `DEBUG` (via `-q`/`-v`/`-vv`) | sem thread name |
| `logs/errors.log` (arquivo) | `WARNING+` sempre | inclui thread name |

**Detalhes importantes:**

- O **root logger** é setado para `DEBUG`, mas cada handler tem seu próprio threshold. Isso é o pattern canônico do `logging`: a hierarquia controla o que pode propagar; os handlers controlam o que efetivamente sai.
- Limpa handlers pré-existentes (`root.removeHandler`) — evita logs duplicados em reentradas (testes, REPL).
- **Silencia ruído** de bibliotecas (`urllib3`, `PIL`) para `WARNING+`, mantendo o log da aplicação limpo.
- O log de arquivo **sempre inclui `threadName`** — crítico, porque downloads são paralelos.

---

### 4.4 [`links.py`](unificador/links.py) — Extração e deduplicação de URLs

```python
_URL_PATTERN = re.compile(r'https?://[^\s"\'<>]+')
```

Regex deliberadamente permissivo: aceita qualquer caractere até encontrar whitespace ou delimitador comum em HTML/quotes. Após o match, faz `.rstrip('.,;)>]"\'')` para remover **pontuação parasita** no fim da URL (caso típico: URLs no fim de uma frase).

**Deduplicação preserva ordem**: usa `set` para *lookup* O(1) e `list` para ordem. Isso importa porque a **ordem dos URLs determina a ordem das páginas no PDF final**.

---

### 4.5 [`http.py`](unificador/http.py) — Sessão HTTP resiliente

Constrói uma `requests.Session` com um `HTTPAdapter` montado em ambos os esquemas (`http://`, `https://`). O coração é o objeto `Retry`:

```python
Retry(
    total=max_retries, connect=max_retries, read=max_retries, status=max_retries,
    backoff_factor=backoff,
    status_forcelist=(408, 425, 429, 500, 502, 503, 504),
    allowed_methods=frozenset({"GET", "HEAD"}),
    raise_on_status=False,
    respect_retry_after_header=True,
)
```

**Decisões críticas:**

- **`backoff_factor=1.0`** → sleeps de `1, 2, 4, 8...` segundos entre tentativas. Suficiente para superar 429s transientes sem afogar o servidor.
- **`status_forcelist`** explícito: apenas códigos genuinamente transientes. `404` e `403` **não** são retriáveis — falham rápido.
- **`allowed_methods` limitado a GET/HEAD**: retries em métodos não-idempotentes são perigosos.
- **`respect_retry_after_header=True`**: se o servidor mandar `Retry-After`, obedecemos.
- **`raise_on_status=False`**: a decisão de levantar fica com o chamador (em `_download_one`), que precisa do `response` para extrair contexto.
- **Pool sizing**: `pool_connections=32, pool_maxsize=32` — generoso o bastante para o pool de threads sem desperdiçar sockets.

---

### 4.6 [`downloader.py`](unificador/downloader.py) — Download paralelo com streaming

Núcleo operacional do pipeline. Três responsabilidades:

#### 4.6.1 Resolução de extensão — [`_resolve_extension`](unificador/downloader.py#L37-L46)

A ordem é deliberada:

1. **Content-Type do response** (mais confiável) → mapeia via `_CT_TO_EXT`.
2. **Extensão da URL** (se aceita).
3. **Fallback via `mimetypes.guess_extension`**.
4. **Default `.pdf`** quando tudo falha.

Isso lida com URLs que escondem o tipo real (ex: `?download=1`) ou servem PDFs sem extensão na path.

#### 4.6.2 Download atômico — [`_download_one`](unificador/downloader.py#L49-L100)

Quatro pontos a destacar:

**(a) Skip por existência prévia.** Antes de qualquer rede, procura `{index:03d}.*` no destino — se existe com extensão aceita, retorna `skipped=True`. Habilita o **resume** após falhas: rodar de novo só re-baixa o que faltou.

**(b) Streaming com guard.** Usa `stream=True` e itera em chunks de 64KB. O guard é dual:

- **Pré-flight**: se `Content-Length` no header > `max_bytes`, recusa antes de baixar.
- **Live**: acumula bytes escritos; se ultrapassar `max_bytes` durante o stream, aborta. Cobre servidores que mentem sobre `Content-Length` ou enviam `Transfer-Encoding: chunked`.

**(c) Escrita atômica.** Escreve em `*.part`, depois `Path.replace()` — no POSIX é atômico; no Windows é "tão atômico quanto possível". Garante que ninguém observe um arquivo `001.pdf` parcial: ou ele está completo, ou nem existe.

**(d) Indexação `001`, `002`, ...** O índice **preserva a ordem original** das URLs no arquivo, o que se torna a **ordem das páginas no PDF final**.

#### 4.6.3 Orquestração paralela — [`download_all`](unificador/downloader.py#L103-L135)

```python
with session, ThreadPoolExecutor(max_workers=config.max_workers, thread_name_prefix="dl") as pool:
    futures = [pool.submit(_download_one, session, i, url, dest, ...) for i, url in enumerate(urls, start=1)]
    for future in as_completed(futures):
        results.append(future.result())
results.sort(key=lambda r: r.index)
```

- **Threads, não processos**: download é I/O-bound; o GIL não é gargalo, threads são muito mais baratas.
- **Session compartilhada**: `requests.Session` é **thread-safe para GETs concorrentes**. Compartilhar o pool de conexões reduz overhead de TLS handshake.
- **`as_completed`**: processa resultados conforme chegam (não na ordem de submissão) — mais reativo.
- **Sort final**: como `as_completed` retorna fora de ordem, ordenamos por `index` antes de devolver. A camada de cima recebe resultados na ordem das URLs originais.
- **`thread_name_prefix="dl"`**: nomes amigáveis nos logs (`dl_0`, `dl_1`, ...).

---

### 4.7 [`images.py`](unificador/images.py) — Normalização para A4

#### Orientação via EXIF

Câmeras gravam imagens no sensor + uma tag EXIF de orientação. Se você ignorar, fotos de celular vêm rotacionadas. [`_normalize_orientation`](unificador/images.py#L31-L38) faz:

1. Lê a tag `Orientation` (códigos 3, 6, 8 → rotações 180°, 270°, 90°).
2. Aplica a rotação.
3. **Força retrato**: se `width > height`, rotaciona +90°. A4 é retrato; landscape sempre passa para retrato.

#### Encaixe em A4

```python
image.thumbnail((A4_WIDTH_PX, A4_HEIGHT_PX), Image.Resampling.LANCZOS)
page = Image.new("RGB", (A4_WIDTH_PX, A4_HEIGHT_PX), "white")
x = (A4_WIDTH_PX - image.width) // 2
y = (A4_HEIGHT_PX - image.height) // 2
page.paste(image, (x, y))
```

- **`thumbnail`** (não `resize`): preserva aspect ratio, redimensiona **só se necessário** (in-place, **respeita o limite máximo**).
- **LANCZOS**: melhor filtro de resampling para downscaling fotográfico (preserva nitidez).
- **Canvas branco + centralização**: o padding evita esticar a imagem; sempre fica em página A4 com margem branca.
- **`resolution=200`**: salva o PDF com 200 dpi (consistente com `A4_*_PX`).

#### Conversão para RGB

`.convert("RGB")` é **obrigatório** antes de salvar PDF — PDF não suporta paletas indexadas ou modos exóticos do PIL (P, LA, RGBA com alpha, etc).

---

### 4.8 [`pdfs.py`](unificador/pdfs.py) — Merge e ajuste de páginas

Recebe lista de caminhos (PDFs e/ou imagens) e produz um único PDF.

#### `_is_a4` / `_fit_to_a4` — [`pdfs.py:22-44`](unificador/pdfs.py#L22-L44)

Detecta páginas que **já são A4** (dentro da tolerância) e as deixa intactas. Para as demais:

```python
scale = min(A4_WIDTH_PT / width, A4_HEIGHT_PT / height)
tx = (A4_WIDTH_PT - width * scale) / 2
ty = (A4_HEIGHT_PT - height * scale) / 2
canvas = PageObject.create_blank_page(width=A4_WIDTH_PT, height=A4_HEIGHT_PT)
page.add_transformation(Transformation().scale(scale).translate(tx, ty))
canvas.merge_page(page)
```

**Letterboxing matemático puro:** calcula a escala que cabe a página original dentro do A4 (`min` dos dois ratios = "fit"), translada para centralizar, mescla no canvas. Aspect ratio preservado, nada cortado.

**Por que não regerar via Pillow?** Porque o PDF original pode conter texto vetorial, hyperlinks, fontes embutidas — transformações via `pypdf` preservam tudo isso.

#### `_append_pdf`

Aceita tanto `Path` (PDF em disco) quanto `bytes` (imagem convertida em memória via [`image_to_pdf_bytes`](unificador/images.py#L41-L58)) — o `isinstance` dispatcha. PDFs já passam pelo `_fit_to_a4`; imagens são geradas já em A4, então `normalize=False` evita trabalho redundante.

#### `build_unified_pdf` — [`pdfs.py:54-79`](unificador/pdfs.py#L54-L79)

- Itera as fontes na **ordem recebida** (= ordem das URLs originais).
- Encapsula qualquer falha em `PdfBuildError` (preserva traceback via `from e`).
- **Falha explicitamente se total_pages == 0**: PDF vazio não é um arquivo válido.
- Cria o diretório de saída sob demanda.

---

### 4.9 [`pipeline.py`](unificador/pipeline.py) — Orquestração

A camada de aplicação. Funções:

| Função | Responsabilidade |
|---|---|
| [`discover_propostas`](unificador/pipeline.py#L75-L81) | Lista `.txt` no diretório; filtra por `only` (case-insensitive) |
| [`process_proposta`](unificador/pipeline.py#L30-L72) | Pipeline completo para uma proposta |
| [`run_batch`](unificador/pipeline.py#L84-L93) | Itera sobre todas as propostas |

#### `PropostaResult` — dataclass de resultado

```python
@dataclass(frozen=True)
class PropostaResult:
    name: str
    output: Path | None
    downloaded: int
    failed_downloads: int
    pages: int
    skipped: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.output is not None
```

**API rica e imutável:** o chamador tem acesso a contadores granulares (downloads OK, downloads falhos, páginas no PDF). A propriedade `.ok` encapsula "o que conta como sucesso" — útil para evitar lógica espalhada.

#### `process_proposta` — defensive try/except

O `try/except Exception` no final é **intencional**:

- A função **nunca propaga** exceções para `run_batch`. Toda falha vira um `PropostaResult` com `.error`.
- `log.exception()` preserva o traceback nos logs.
- Uma proposta corrompida **não derruba o batch inteiro** — comportamento essencial para jobs noturnos não-supervisionados.

#### Short-circuits em ordem

1. Output já existe + sem `force` → skip cedo (poupa rede).
2. Lista de URLs vazia → erro claro, sem fazer nada.
3. Todos os downloads falharam → erro antes de tentar gerar PDF (que falharia de qualquer jeito).

---

### 4.10 [`cli.py`](unificador/cli.py) — Interface de linha de comando

Três funções privadas + `main`:

- [`_parse_args`](unificador/cli.py#L16-L48): contrato com argparse. **Cada flag pode sobrescrever a `Config` padrão**, mas só faz override se o usuário passou explicitamente (default = `None`).
- [`_build_config`](unificador/cli.py#L51-L68): traduz `Namespace` → dict de overrides → `Config`. Valida e satura mínimos (`max(1, ...)`, `max(0, ...)`) — programação defensiva nos boundaries.
- [`main`](unificador/cli.py#L71-L102): orquestra tudo e codifica o **contrato de exit codes**:

| Exit | Significado |
|---|---|
| `0` | Tudo OK (inclui "todos skipped") |
| `1` | Pelo menos uma proposta falhou |
| `2` | Nenhuma proposta foi processada (diretório vazio) |

Exit codes distintos permitem que orquestradores externos (cron, CI, PHP) reajam diferente.

#### Limpeza de `tmp/`

- `--clean-tmp`: limpa **antes** de rodar (estado fresco).
- `--keep-tmp`: preserva **depois** de rodar (debug).
- Padrão: limpa após sucesso completo, preserva em caso de falha (para investigação).

---

## 5. Decisões de Design

### 5.1 Por que `dataclass(frozen=True)` em vez de classes regulares?

- **Thread-safety por construção**: imutabilidade elimina classes inteiras de bugs concorrentes.
- **`__eq__` e `__hash__` grátis**: úteis em testes e estruturas.
- **`replace()` substitui setters**: cópia com mudança é explícita; mutação é proibida.

### 5.2 Por que threads e não asyncio?

- **Dependências síncronas**: `requests`, `Pillow`, `pypdf` são todos síncronos. Convertê-las para async exigiria `aiohttp` + thread pool para o resto, ou trocar bibliotecas inteiras.
- **I/O-bound**: o GIL libera durante I/O de rede, então threads colhem o benefício de paralelismo real.
- **5–10 workers**: muito além disso, o gargalo passa a ser a banda do servidor remoto.

### 5.3 Por que `requests.Session` compartilhada entre threads?

A documentação da `requests` confirma thread-safety para GETs. O ganho é o **pool de conexões reutilizado** — TLS handshake é caro, e o mesmo CDN é frequente em múltiplas URLs.

### 5.4 Por que pré-converter imagens em memória (`bytes`) antes de mesclar?

Alternativa seria salvar cada imagem como PDF temporário no disco. **Custo extra de I/O** sem ganho — o BytesIO mantém tudo em RAM, que é abundante para PDFs de uma página.

### 5.5 Por que normalizar para A4 e não preservar o tamanho original?

Requisito de negócio: o PDF final é impresso/visualizado em formato padrão. **Consistência visual** (sem páginas de tamanhos diferentes) é importante para o destinatário.

---

## 6. Concorrência e Performance

### Modelo de paralelismo

- **Nível 1 (entre URLs)**: `ThreadPoolExecutor` com `max_workers` threads.
- **Nível 2 (entre propostas)**: **serial**. Cada proposta é processada uma após a outra.

**Por que serial entre propostas?** Cada proposta já satura I/O com seu próprio pool; rodar várias em paralelo só competiria por banda e disco sem ganho real. Além disso, logs ficam **legíveis** quando há uma proposta ativa por vez.

### Pontos de contenção

| Recurso | Limitante |
|---|---|
| Sockets TCP | `pool_maxsize=32` por adapter (mais que `max_workers=5` padrão) |
| Disco | Escrita sequencial no PDF final (operação rápida vs. download) |
| CPU | Apenas durante `image_to_pdf_bytes` (LANCZOS resampling) |
| Memória | Imagens grandes carregadas em RAM; PDF montado em `PdfWriter` antes de escrever |

### Tunables

| Parâmetro | Default | Quando ajustar |
|---|---|---|
| `max_workers` | 5 | Aumentar se URLs vêm de múltiplos hosts; reduzir se o host alvo rate-limita |
| `max_retries` | 3 | Aumentar para hosts instáveis; reduzir para falhar rápido em desenvolvimento |
| `retry_backoff` | 1.0 | Aumentar (2.0+) para evitar piorar rate limit em 429 |
| `max_download_bytes` | 200 MB | Reduzir para evitar download abusivo; aumentar para vídeos/PDFs grandes |
| `connect_timeout` / `read_timeout` | 10s / 60s | Aumentar para redes lentas; reduzir para falhar rápido |

---

## 7. Tratamento de Erros

### Filosofia: **erro local, batch global**

```
Erro em 1 URL    ─▶ DownloadResult com error set, segue o baile
Erro em N URLs   ─▶ PropostaResult com error="all downloads failed"
Erro inesperado  ─▶ log.exception() + PropostaResult com .error
Tudo OK          ─▶ exit 0
Algumas falharam ─▶ exit 1 (orquestrador percebe)
Nada processado  ─▶ exit 2 (config error)
```

### Catch granular vs. catch genérico

Em [`_download_one`](unificador/downloader.py#L95-L100):

```python
except DownloadError as e:        # erros de domínio: logamos como warning
    return DownloadResult(..., error=str(e))
except requests.RequestException as e:  # erros de transporte: idem
    return DownloadResult(..., error=str(e))
```

Outras exceções (bugs, `OSError` de disco cheio) **propagam** para `process_proposta`, onde o catch genérico as registra com traceback completo e converte em `PropostaResult.error`.

### `raise ... from e`

Em [`images.py`](unificador/images.py#L57-L58) e [`pdfs.py`](unificador/pdfs.py#L68-L69):

```python
raise ImageConversionError(f"failed to convert {image_path}: {e}") from e
```

O `from e` preserva a **cadeia de tracebacks** — debugar fica trivial mesmo com várias camadas.

---

## 8. Modelo de Configuração

```
defaults em Config()
       │
       ▼
overrides via _build_config() ──── argparse.Namespace
       │
       ▼
Config.with_overrides(**dict) ──── dataclasses.replace(self, **changes)
       │
       ▼
Config imutável passa por parâmetro em todo o pipeline
```

**Imutabilidade end-to-end.** Nenhum módulo modifica `Config`. Para variações controladas (testes, branches lógicas), `with_overrides()` produz uma nova `Config` derivada.

---

## 9. Execução

### Instalação

```bash
pip install -r requirements.txt
# ou (modo dev/instalável)
pip install -e .
```

### Uso básico

```bash
# Processa todas as propostas em propostas/
python -m unificador

# Processa só uma específica (nome sem .txt)
python -m unificador -p 13210

# Força regenerar mesmo se o PDF já existe
python -m unificador --force

# Verbose máximo (-vv = DEBUG)
python -m unificador -vv

# Customizar diretórios
python -m unificador --propostas-dir ./entrada --output-dir ./saida

# Mais paralelismo, mais retries, limite de tamanho
python -m unificador --workers 10 --retries 5 --max-size-mb 500

# Debug: preserva tmp/
python -m unificador --keep-tmp -vv

# Reset completo
python -m unificador --clean-tmp --force
```

### Como entry point instalado

Após `pip install -e .`, o `[project.scripts]` em [pyproject.toml](pyproject.toml#L17-L18) expõe o comando:

```bash
unificador -p 13210 --force
```

---

## 10. Estrutura de Diretórios em Runtime

```
unificar_todas/
├── propostas/              # ENTRADA: um .txt por proposta com URLs
│   └── links.txt
├── tmp/                    # WORKAREA: descartável
│   ├── links_limpos/       # .txt com URLs deduplicadas
│   │   └── links.txt
│   └── downloads/          # downloads brutos, organizados por proposta
│       └── links/
│           ├── 001.pdf
│           ├── 002.jpg
│           └── ...
├── pdfs_finais/            # SAÍDA: um .pdf por proposta
│   └── links.pdf
├── logs/
│   └── errors.log          # WARNING+ persistente
└── unificador/             # código-fonte (pacote)
```

**Convenção:** o `stem` do `.txt` de entrada define o `stem` do `.pdf` de saída. `propostas/13210.txt` → `pdfs_finais/13210.pdf`.

---

## 11. Extensibilidade

### Adicionar suporte a novo tipo de arquivo

1. Adicionar a extensão em `IMAGE_EXTENSIONS` ou criar um novo set em [config.py](unificador/config.py#L12-L14).
2. Atualizar `_CT_TO_EXT` em [downloader.py](unificador/downloader.py#L20-L25).
3. Adicionar branch em [`build_unified_pdf`](unificador/pdfs.py#L54-L79).

### Trocar transporte HTTP

Toda a configuração de `Session` está em [`http.py`](unificador/http.py). Substituir por `httpx`, `aiohttp` ou adicionar proxies é cirúrgico.

### Plugar uma API web na frente

O pipeline é importável (`from unificador import process_proposta, Config, run_batch`). Para expor via FastAPI/Flask, basta envolver `process_proposta` em um endpoint — toda a lógica está desacoplada da CLI.

### Adicionar telemetria

Os `dataclass` de resultado (`DownloadResult`, `PropostaResult`) já carregam todos os contadores necessários. Basta serializar e enviar para o backend de métricas.

---

## 12. Limitações Conhecidas

| Limitação | Mitigação atual / sugerida |
|---|---|
| Não suporta autenticação HTTP (Bearer, Basic, cookies) | Estender `build_session()` para aceitar headers/auth |
| Não persiste estado entre runs (além do skip por arquivo existente) | OK para o caso de uso; para batches gigantes considerar um manifest JSON |
| `ThreadPoolExecutor` não é cancelável de forma graceful via Ctrl+C no Windows | Limitação do Python; downloads em curso terminam antes do exit |
| PDFs com criptografia/senha → `pypdf` falha | Detectar e logar como erro de domínio (atualmente cai no catch genérico) |
| Imagens com profundidade exótica (16-bit, CMYK) podem perder cor no `.convert("RGB")` | Aceitável para o caso de uso (documentos, não arte) |
| Sem testes automatizados | Adicionar suite com `pytest` + fixtures HTTP (responses/httpretty) |

---

## Apêndice A — Glossário

- **Proposta**: unidade de trabalho. Um `.txt` com URLs → um `.pdf` final.
- **Letterboxing**: técnica de encaixar conteúdo de aspect ratio diferente em um canvas sem cortar (adiciona barras/padding).
- **A4**: 595.276 × 841.890 pt (PostScript) = 210 × 297 mm.
- **Streaming download**: ler resposta HTTP em chunks em vez de carregar tudo em memória.
- **Backoff exponencial**: espera crescente entre retries (1s, 2s, 4s, 8s...).
- **Idempotência**: executar duas vezes produz o mesmo resultado da primeira.

## Apêndice B — Dependências externas

| Pacote | Versão | Uso |
|---|---|---|
| `Pillow` | ≥10.3, <12 | Manipulação de imagem, leitura EXIF, conversão para PDF |
| `pypdf` | ≥4.2, <6 | Leitura, transformação e escrita de PDFs |
| `requests` | ≥2.32, <3 | Cliente HTTP com sessões e adapters |
| `urllib3` | ≥2.2, <3 | `Retry` policy (transitiva via requests, mas pinned) |
