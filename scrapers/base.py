from abc import ABC, abstractmethod
from typing import List
from schemas import ProdutoOferta

class BaseScraper(ABC):
    def __init__(self, nome_rede: str, base_url: str):
        self.nome_rede = nome_rede
        self.base_url = base_url.rstrip("/")

    @abstractmethod
    async def buscar(self, termo: str, limite: int = 10) -> List[ProdutoOferta]:
        pass
