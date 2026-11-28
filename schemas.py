from pydantic import BaseModel
from typing import Optional

class ProdutoOferta(BaseModel):
    rede: str
    nome: str
    marca: Optional[str] = None
    preco_atual: float
    preco_original: Optional[float] = None
    em_promocao: bool
    desconto_percentual: Optional[float] = None
    link: str
    imagem: Optional[str] = None
