import asyncio
import math
import re
import unicodedata
from typing import Dict, List, Optional

from cachetools import TTLCache
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from schemas import ProdutoOferta
from scrapers.vtex_store import VtexScraper

app = FastAPI(
    title="API Preços Chá de Bebê - RJ",
    description="Busca e compara preços e promoções de itens infantis nas redes do Rio de Janeiro.",
    version="1.2.3",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Após validar em produção, você pode restringir ao domínio do seu site
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

cache = TTLCache(maxsize=200, ttl=1800)

LOJAS_RJ = [
    VtexScraper("Drogaria Venancio", "https://www.drogariavenancio.com.br"),
    VtexScraper("Drogarias Pacheco", "https://www.drogariaspacheco.com.br"),
    VtexScraper("Drogasmil", "https://www.drogasmil.com.br"),
    VtexScraper("Droga Raia", "https://www.drogaraia.com.br"),
    VtexScraper("Supermercado Zona Sul", "https://www.zonasul.com.br"),
    VtexScraper("Prezunic", "https://www.prezunic.com.br"),
    VtexScraper("Supermercados Guanabara", "https://www.guanabara.com.br"),
    VtexScraper("SuperMarket", "https://www.supermarket.com.br"),
]

MARCAS_POR_CATEGORIA: Dict[str, List[str]] = {
    "fralda": ["pampers", "huggies", "pompom", "cremer", "babysec", "mamypoko"],
    "lenco": ["pampers", "huggies", "johnson", "turma da monica", "topz", "granado"],
    "pomada": ["bepantol", "hipoglos", "dermodex", "desitin", "natus"],
    "sabonete": ["johnson", "granado", "dove", "mustela", "cetaphil", "huggies", "pampers"],
    "banho": ["johnson", "granado", "dove", "mustela", "cetaphil"],
    "mamadeira": ["avent", "mam", "nuk", "lillo", "munchkin", "dr. brown"],
}

TODAS_MARCAS_PRIORITARIAS: List[str] = sorted(
    {m for marcas in MARCAS_POR_CATEGORIA.values() for m in marcas},
    key=len,
    reverse=True,
)

MARCAS_EXIBICAO: List[str] = [
    "Pampers", "Huggies", "Babysec", "Granado", "Bepantol",
    "Johnson's", "Cremer", "Mamypoko", "Buba", "Mustela",
    "Dove", "Fisher-Price", "Chicco", "Minasrey", "Papi",
    "Pompom", "Hipoglos", "Dermodex", "Desitin", "Natus",
]

MIN_UNIDADES_POR_TAMANHO: Dict[str, int] = {
    "rn": 16,
    "p": 20,
    "m": 30,
    "g": 30,
    "xg": 28,
    "xxg": 24,
}

TAMANHOS_FRALDA_VALIDOS = {"rn", "p", "m", "g", "xg", "xxg"}
TERMOS_EXCLUIDOS_FRALDA = (
    "splashers",
    "nadar",
    "piscina",
    "agua",
    "adulto",
    "geriatrica",
    "noturna adulta",
)


class PedidoSincronizacao(BaseModel):
    itens: List[str]
    cep_rj: str = "22790-701"
    apenas_promocoes: bool = False
    focar_marcas: bool = True


def _normalizar_texto(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return " ".join(sem_acento.lower().split())


def _chave_canonica_marca(marca: str) -> str:
    norm = _normalizar_texto(marca)
    if norm.startswith("johnson"):
        return "johnson"
    return norm


def _extrair_tamanho_fralda(texto_norm: str) -> Optional[str]:
    if (
        "recem nascido" in texto_norm
        or "recem-nascido" in texto_norm
        or re.search(r"\brn\b", texto_norm)
    ):
        return "rn"
    match = re.search(r"\b(xxg|xg|p|m|g)\b", texto_norm)
    return match.group(1) if match else None


def _extrair_qtd_unidades(nome_produto: str) -> Optional[int]:
    match = re.search(
        r"(\d+)\s*(?:unid(?:ades)?|un\b|tiras?)\b",
        nome_produto or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    qtd = int(match.group(1))
    return qtd if qtd > 0 else None


def _limpar_termo_busca(consulta: str) -> str:
    q_norm = _normalizar_texto(consulta)
    if "fralda" in q_norm:
        tam = _extrair_tamanho_fralda(q_norm)
        return f"fralda {tam}" if tam else "fralda infantil"

    for ruido in ("pacote de ", "unidade ", "unidades ", "kit de "):
        q_norm = q_norm.replace(ruido, "")
    return q_norm.strip()


def _validar_aderencia_item(prod: ProdutoOferta, consulta: str) -> bool:
    q_norm = _normalizar_texto(consulta)
    prod_norm = _normalizar_texto(f"{prod.marca or ''} {prod.nome or ''}")

    if "fralda" in q_norm:
        if any(termo in prod_norm for termo in TERMOS_EXCLUIDOS_FRALDA):
            return False

        tam_desejado = _extrair_tamanho_fralda(q_norm)
        if tam_desejado:
            tokens = re.findall(r"[a-z0-9]+", prod_norm)
            tamanhos_no_produto = [t for t in tokens if t in TAMANHOS_FRALDA_VALIDOS]

            if tam_desejado == "rn":
                return "rn" in tamanhos_no_produto or "recem" in prod_norm

            if tam_desejado not in tamanhos_no_produto:
                return False

            outros_tamanhos = [t for t in tamanhos_no_produto if t != tam_desejado]
            if outros_tamanhos:
                return False

    return True


def _marcas_alvo_para_consulta(consulta: str) -> List[str]:
    q_norm = _normalizar_texto(consulta)
    selecionadas: List[str] = []

    for palavra_chave, marcas in MARCAS_POR_CATEGORIA.items():
        if palavra_chave in q_norm:
            for m in marcas:
                if m not in selecionadas:
                    selecionadas.append(m)

    return selecionadas if selecionadas else TODAS_MARCAS_PRIORITARIAS


def _filtrar_principais_marcas(
    produtos: List[ProdutoOferta],
    consulta: str,
) -> List[ProdutoOferta]:
    alvos = _marcas_alvo_para_consulta(consulta)
    filtrados: List[ProdutoOferta] = []

    for prod in produtos:
        alvo_texto = _normalizar_texto(f"{prod.marca or ''} {prod.nome or ''}")
        if any(marca in alvo_texto for marca in alvos):
            filtrados.append(prod)

    return filtrados


def _extrair_marcas_resumo(ofertas: List[ProdutoOferta], limite: int = 4) -> Optional[str]:
    marcas_unicas: List[str] = []
    vistas = set()

    for o in ofertas:
        if o.marca:
            m_clean = o.marca.strip()
            chave = _chave_canonica_marca(m_clean)
            if m_clean and chave and chave not in vistas:
                vistas.add(chave)
                marcas_unicas.append(m_clean)
                if len(marcas_unicas) >= limite:
                    return ", ".join(marcas_unicas)

    for o in ofertas:
        texto_alvo = _normalizar_texto(f"{o.marca or ''} {o.nome or ''}")
        for marca in MARCAS_EXIBICAO:
            chave = _chave_canonica_marca(marca)
            if chave in vistas:
                continue
            if re.search(rf"\b{re.escape(_normalizar_texto(marca))}\b", texto_alvo):
                vistas.add(chave)
                marcas_unicas.append(marca)
                if len(marcas_unicas) >= limite:
                    return ", ".join(marcas_unicas)

    return ", ".join(marcas_unicas) if marcas_unicas else None


@app.get("/")
async def root() -> Dict[str, object]:
    """Status da API e rotas disponíveis."""
    return {
        "mensagem": "API Preços Chá de Bebê - RJ ativa",
        "versao": "1.2.3",
        "endpoints": [
            "/docs",
            "/buscar?q=fralda+p",
            "/lista-cha-bebe",
            "/sincronizar-lista",
        ],
    }


@app.get("/buscar", response_model=List[ProdutoOferta])
async def buscar_itens(
    q: str = Query(..., description="Item de chá de bebê (ex: fralda p, lenco umedecido)"),
    apenas_promocoes: bool = Query(False, description="Filtrar apenas itens com desconto"),
    focar_marcas: bool = Query(True, description="Priorizar marcas principais da categoria"),
    cep_rj: str = Query("22790-701", description="CEP do Rio de Janeiro para disponibilidade regional"),
) -> List[ProdutoOferta]:
    """Busca um item nas redes do RJ, valida tamanho/categoria, prioriza marcas e ordena por preço."""
    cache_key = f"{_normalizar_texto(q)}_{apenas_promocoes}_{focar_marcas}_{cep_rj.strip()}"
    if cache_key in cache:
        return cache[cache_key]

    termo_loja = _limpar_termo_busca(q)
    tarefas = [loja.buscar(termo_loja, limite=20) for loja in LOJAS_RJ]
    listas_resultados = await asyncio.gather(*tarefas)

    todos_produtos = [
        item
        for sublista in listas_resultados
        for item in sublista
        if _validar_aderencia_item(item, q)
    ]

    if focar_marcas:
        prioritarios = _filtrar_principais_marcas(todos_produtos, q)
        if prioritarios:
            todos_produtos = prioritarios

    if apenas_promocoes:
        todos_produtos = [p for p in todos_produtos if p.em_promocao]

    todos_produtos.sort(key=lambda x: x.preco_atual)

    cache[cache_key] = todos_produtos
    return todos_produtos


@app.get("/lista-cha-bebe")
async def kit_basico_cha_bebe(
    apenas_promocoes: bool = Query(False, description="Filtrar apenas itens em promoção na cesta"),
    focar_marcas: bool = Query(True, description="Priorizar marcas principais da categoria"),
    cep_rj: str = Query("22790-701", description="CEP do Rio de Janeiro"),
) -> Dict[str, List[ProdutoOferta]]:
    """Retorna os 3 menores preços por categoria essencial de chá de bebê."""
    itens_padrao = [
        "fralda recem nascido",
        "fralda p",
        "lenco umedecido",
        "pomada assadura",
        "sabonete liquido bebe",
    ]
    resultado_cesta: Dict[str, List[ProdutoOferta]] = {}

    for item in itens_padrao:
        ofertas = await buscar_itens(
            q=item,
            apenas_promocoes=apenas_promocoes,
            focar_marcas=focar_marcas,
            cep_rj=cep_rj,
        )
        resultado_cesta[item] = ofertas[:3]

    return resultado_cesta


@app.post("/sincronizar-lista")
async def sincronizar_lista(payload: PedidoSincronizacao) -> Dict[str, object]:
    """Calcula faixa de preço para 1 pacote padrão/grande, marcas e oferta destaque no RJ."""
    resultados: Dict[str, Dict[str, object]] = {}

    for nome_item in payload.itens:
        ofertas = await buscar_itens(
            q=nome_item,
            apenas_promocoes=payload.apenas_promocoes,
            focar_marcas=payload.focar_marcas,
            cep_rj=payload.cep_rj,
        )
        ofertas_validas = [
            o for o in ofertas
            if o.preco_atual is not None
            and not math.isnan(float(o.preco_atual))
            and float(o.preco_atual) > 0
        ]
        if not ofertas_validas:
            continue

        norm_item = _normalizar_texto(nome_item)
        eh_fralda = ("fralda" in norm_item) and ("pano" not in norm_item)

        if eh_fralda:
            tam = _extrair_tamanho_fralda(norm_item)
            min_unidades = MIN_UNIDADES_POR_TAMANHO.get(tam or "", 30)
            candidatas = [
                o for o in ofertas_validas
                if (_extrair_qtd_unidades(o.nome or "") is None)
                or (_extrair_qtd_unidades(o.nome or "") >= min_unidades)
            ]
            if not candidatas:
                candidatas = ofertas_validas
        else:
            candidatas = ofertas_validas

        precos_ordenados = sorted(float(o.preco_atual) for o in candidatas)
        n = len(precos_ordenados)
        idx_min = max(0, min(n - 1, math.floor((n - 1) * 0.20)))
        idx_max = max(idx_min, min(n - 1, math.floor((n - 1) * 0.70)))

        min_preco = round(precos_ordenados[idx_min])
        max_preco = max(min_preco, round(precos_ordenados[idx_max]))

        na_faixa = [
            o for o in candidatas
            if (min_preco * 0.85) <= float(o.preco_atual) <= (max_preco * 1.15)
        ]
        base_destaque = na_faixa if na_faixa else candidatas
        promos = [o for o in base_destaque if o.em_promocao]
        melhor = promos[0] if promos else base_destaque[len(base_destaque) // 2]

        preco_melhor = round(float(melhor.preco_atual))
        if preco_melhor < min_preco:
            min_preco = preco_melhor
        if preco_melhor > max_preco:
            max_preco = preco_melhor

        marcas_str = _extrair_marcas_resumo(candidatas, limite=4)

        if melhor.em_promocao:
            nota = f"Em oferta na {melhor.rede}: {melhor.nome}"
        else:
            nota = f"Referência na {melhor.rede}: {melhor.nome}"

        resultados[nome_item] = {
            "tipBrands": marcas_str,
            "tipMinPrice": min_preco,
            "tipMaxPrice": max_preco,
            "tipNote": nota,
            "emPromocao": len(promos) > 0,
            "ofertaDestaque": {
                "rede": melhor.rede,
                "produto": melhor.nome,
                "precoAtual": round(float(melhor.preco_atual), 2),
                "precoOriginal": round(float(melhor.preco_original), 2)
                if melhor.preco_original
                else None,
                "descontoPercentual": round(float(melhor.desconto_percentual))
                if melhor.desconto_percentual
                else None,
                "link": melhor.link,
            },
        }

    return {"itens": resultados}