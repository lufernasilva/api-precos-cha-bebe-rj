import httpx
from typing import List
from schemas import ProdutoOferta
from scrapers.base import BaseScraper

class VtexScraper(BaseScraper):
    async def buscar(self, termo: str, limite: int = 10) -> List[ProdutoOferta]:
        url = f"{self.base_url}/api/catalog_system/pub/products/search/{termo}"
        params = {"_from": 0, "_to": limite - 1}
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }

        resultados: List[ProdutoOferta] = []

        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.get(url, params=params, headers=headers)
                if resp.status_code not in (200, 206):
                    return []
                produtos = resp.json()
            except Exception:
                return []

        for item in produtos:
            try:
                sku = item["items"][0]
                oferta = sku["sellers"][0]["commertialOffer"]

                preco_atual = float(oferta.get("Price", 0))
                preco_lista = float(oferta.get("ListPrice", 0))

                if preco_atual <= 0:
                    continue

                em_promocao = preco_lista > preco_atual
                desconto = (
                    round(((preco_lista - preco_atual) / preco_lista) * 100, 1)
                    if em_promocao else 0.0
                )

                resultados.append(
                    ProdutoOferta(
                        rede=self.nome_rede,
                        nome=item.get("productName", ""),
                        marca=item.get("brand", ""),
                        preco_atual=preco_atual,
                        preco_original=preco_lista if em_promocao else None,
                        em_promocao=em_promocao,
                        desconto_percentual=desconto if em_promocao else None,
                        link=item.get("link", ""),
                        imagem=sku["images"][0]["imageUrl"] if sku.get("images") else None,
                    )
                )
            except (IndexError, KeyError, ValueError):
                continue

        return resultados
