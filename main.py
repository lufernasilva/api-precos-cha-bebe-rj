import asyncio
from typing import Dict, List

from cachetools import TTLCache
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from schemas import ProdutoOferta
from scrapers.vtex_store import VtexScraper

app = FastAPI(
    title="API Preços Chá de Bebê - RJ",
    description="Busca e compara preços e promoções de itens infantis nas redes do Rio de Janeiro.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Em produção, troque "*" pelo domínio do seu chá de bebê
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

cache = TTLCache(maxsize=200, ttl=1800)

LOJAS_RJ = [
    VtexScraper("Drogaria Venancio", "https://www.drogariavenancio.com.br"),
    VtexScraper("Drogarias Pacheco", "https://www.drogariaspacheco.com.br"),
    VtexScraper("Supermercado Zona Sul", "https://www.zonasul.com.br"),
    VtexScraper("Prezunic", "https://www.prezunic.com.br"),
]


class PedidoSincronizacao(BaseModel):
    itens: List[str]
    cep_rj: str = "22790-701"
    apenas_promocoes: bool = False


@app.get("/")
async def root() -> Dict[str, object]:
    """Status da API e rotas disponíveis."""
    return {
        "mensagem": "API Preços Chá de Bebê - RJ ativa",
        "endpoints": [
            "/docs",
            "/buscar?q=fralda+rn",
            "/lista-cha-bebe",
            "/sincronizar-lista",
        ],
    }


@app.get("/buscar", response_model=List[ProdutoOferta])
async def buscar_itens(
    q: str = Query(..., description="Item de chá de bebê (ex: fralda pampers rn, lenco umedecido)"),
    apenas_promocoes: bool = Query(False, description="Filtrar apenas itens com desconto"),
    cep_rj: str = Query("22790-701", description="CEP do Rio de Janeiro para disponibilidade regional"),
) -> List[ProdutoOferta]:
    """Busca um item nas redes do RJ e ordena do menor para o maior preço."""
    cache_key = f"{q.strip().lower()}_{apenas_promocoes}_{cep_rj.strip()}"
    if cache_key in cache:
        return cache[cache_key]

    tarefas = [loja.buscar(q, limite=15) for loja in LOJAS_RJ]
    listas_resultados = await asyncio.gather(*tarefas)

    todos_produtos = [item for sublista in listas_resultados for item in sublista]

    if apenas_promocoes:
        todos_produtos = [p for p in todos_produtos if p.em_promocao]

    todos_produtos.sort(key=lambda x: x.preco_atual)

    cache[cache_key] = todos_produtos
    return todos_produtos


@app.get("/lista-cha-bebe")
async def kit_basico_cha_bebe(
    apenas_promocoes: bool = Query(False, description="Filtrar apenas itens em promoção na cesta"),
    cep_rj: str = Query("22790-701", description="CEP do Rio de Janeiro"),
) -> Dict[str, List[ProdutoOferta]]:
    """Retorna os 3 menores preços por categoria essencial de chá de bebê."""
    itens_padrao = [
        "fralda recem nascido",
        "lenco umedecido",
        "pomada assadura",
        "sabonete liquido bebe",
    ]
    resultado_cesta: Dict[str, List[ProdutoOferta]] = {}

    for item in itens_padrao:
        ofertas = await buscar_itens(
            q=item,
            apenas_promocoes=apenas_promocoes,
            cep_rj=cep_rj,
        )
        resultado_cesta[item] = ofertas[:3]

    return resultado_cesta


@app.post("/sincronizar-lista")
async def sincronizar_lista(payload: PedidoSincronizacao) -> Dict[str, object]:
    """Calcula faixa de preço, marcas reais e promoções vigentes no RJ para cada item nominal."""
    resultados: Dict[str, Dict[str, object]] = {}

    for nome_item in payload.itens:
        ofertas = await buscar_itens(
            q=nome_item,
            apenas_promocoes=payload.apenas_promocoes,
            cep_rj=payload.cep_rj,
        )
        if not ofertas:
            continue

        precos = [o.preco_atual for o in ofertas if o.preco_atual > 0]
        if not precos:
            continue

        min_preco = round(min(precos))
        amostra_teto = precos[: min(5, len(precos))]
        max_preco = max(min_preco, round(max(amostra_teto)))

        # Extrai marcas únicas das principais ofertas sem repetir
        marcas_unicas: List[str] = []
        for o in ofertas[:8]:
            if o.marca:
                m_clean = o.marca.strip()
                if m_clean and m_clean.lower() not in [m.lower() for m in marcas_unicas]:
                    marcas_unicas.append(m_clean)
            if len(marcas_unicas) >= 4:
                break

        promos = [o for o in ofertas if o.em_promocao]
        if promos:
            melhor = promos[0]
            de_txt = f" (de R$ {melhor.preco_original:.2f})" if melhor.preco_original else ""
            desc_txt = f" • {melhor.desconto_percentual:.0f}% OFF" if melhor.desconto_percentual else ""
            nota = (
                f"🔥 Promoção em {melhor.rede}: {melhor.nome} por "
                f"R$ {melhor.preco_atual:.2f}{de_txt}{desc_txt}."
            )
        else:
            melhor = ofertas[0]
            nota = f"Menor oferta atual em {melhor.rede}: {melhor.nome} por R$ {melhor.preco_atual:.2f}."

        resultados[nome_item] = {
            "tipBrands": ", ".join(marcas_unicas) if marcas_unicas else None,
            "tipMinPrice": min_preco,
            "tipMaxPrice": max_preco,
            "tipNote": nota,
            "emPromocao": len(promos) > 0,
            "linkMelhorOferta": melhor.link,
        }

    return {"itens": resultados}