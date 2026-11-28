import math
import re
import unicodedata
from typing import Any, Dict, List, Optional


MARCAS_CONHECIDAS = [
    "Pampers",
    "Huggies",
    "Babysec",
    "Granado",
    "Bepantol",
    "Johnson's",
    "Johnson",
    "Cremer",
    "Mamypoko",
    "Buba",
    "Mustela",
    "Dove",
    "Fisher-Price",
    "Chicco",
    "Minasrey",
    "Papi",
]


def _normalizar(texto: str) -> str:
    nfkd = unicodedata.normalize("NFD", texto or "")
    sem_acento = "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")
    return sem_acento.lower().strip()


def _extrair_qtd_unidades(nome_produto: str) -> Optional[int]:
    match = re.search(r"\b(\d+)\s*(?:unid(?:ades)?|un|tiras?)\b", nome_produto or "", re.IGNORECASE)
    if not match:
        return None
    qtd = int(match.group(1))
    return qtd if qtd > 0 else None


def _extrair_marcas_principais(ofertas: List[Dict[str, Any]], limite: int = 4) -> Optional[str]:
    encontradas: List[str] = []
    vistas = set()

    for o in ofertas:
        nome_prod = str(o.get("nome") or "")
        marca_campo = str(o.get("marca") or "").strip()
        texto_alvo = f"{marca_campo} {nome_prod}".lower()

        for marca in MARCAS_CONHECIDAS:
            chave = _normalizar(marca)
            if chave in vistas:
                continue
            if re.search(rf"\b{re.escape(chave)}\b", _normalizar(texto_alvo)):
                vistas.add(chave)
                encontradas.append(marca)
                if len(encontradas) >= limite:
                    return ", ".join(encontradas)

    return ", ".join(encontradas) if encontradas else None


def calcular_faixa_pacote_padrao(
    nome_item_lista: str,
    ofertas: List[Dict[str, Any]],
    marcas_fallback: Optional[str] = None,
) -> Dict[str, Any]:
    ofertas_validas = []
    for o in ofertas:
        try:
            preco = float(o.get("preco_atual"))
        except (TypeError, ValueError):
            continue
        if math.isnan(preco) or preco <= 0:
            continue

        nome_prod = str(o.get("nome") or "")
        qtd = _extrair_qtd_unidades(nome_prod)
        ofertas_validas.append({
            **o,
            "_preco": preco,
            "_qtd": qtd,
        })

    if not ofertas_validas:
        return {}

    norm_item = _normalizar(nome_item_lista)
    eh_fralda = ("fralda" in norm_item) and ("pano" not in norm_item)
    min_unidades = 30 if eh_fralda else 1

    candidatas = [
        o for o in ofertas_validas
        if o["_qtd"] is None or o["_qtd"] >= min_unidades
    ]
    if not candidatas:
        candidatas = ofertas_validas

    precos_ord = sorted(o["_preco"] for o in candidatas)
    n = len(precos_ord)

    idx_min = max(0, min(n - 1, math.floor((n - 1) * 0.25)))
    idx_max = max(idx_min, min(n - 1, math.floor((n - 1) * 0.80)))

    min_p = round(precos_ord[idx_min])
    max_p = max(min_p, round(precos_ord[idx_max]))

    na_faixa = [
        o for o in candidatas
        if (min_p * 0.85) <= o["_preco"] <= (max_p * 1.15)
    ]
    base_destaque = na_faixa if na_faixa else candidatas

    promo = next((o for o in base_destaque if o.get("em_promocao")), None)
    melhor = promo or base_destaque[len(base_destaque) // 2]

    marcas_principais = _extrair_marcas_principais(candidatas) or marcas_fallback

    rede = melhor.get("rede") or "Loja RJ"
    nome_melhor = melhor.get("nome") or nome_item_lista
    nota = f"Em oferta na {rede}: {nome_melhor}" if promo else f"Referência na {rede}: {nome_melhor}"

    preco_orig = melhor.get("preco_original")
    desc_pct = melhor.get("desconto_percentual")

    resultado: Dict[str, Any] = {
        "tipMinPrice": min_p,
        "tipMaxPrice": max_p,
        "tipNote": nota,
        "ofertaDestaque": {
            "rede": rede,
            "produto": nome_melhor,
            "precoAtual": float(melhor["_preco"]),
            "precoOriginal": float(preco_orig) if preco_orig is not None else None,
            "descontoPercentual": round(float(desc_pct)) if desc_pct is not None else None,
            "link": melhor.get("link"),
        },
    }

    if marcas_principais:
        resultado["tipBrands"] = marcas_principais

    return resultado