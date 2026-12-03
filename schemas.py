"""Schemas Pydantic da saída do agente de documentos municipais.

Campos são obrigatórios na resposta, mas aceitam null quando não identificados.
Não aceitar coerções nem atributos extras evita salvar respostas malformadas.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class DocumentFields(StrictSchema):
    prefeitura: str | None = Field(description='Prefeitura / município', max_length=5000)
    orgao: str | None = Field(description='Órgão responsável', max_length=5000)
    tipo: str | None = Field(description='Tipo de documento', max_length=5000)
    numero: str | None = Field(description='Número do documento principal', max_length=5000)
    credor: str | None = Field(description='Credor / razão social', max_length=5000)
    cnpj_cpf: str | None = Field(description='CPF / CNPJ do credor', max_length=5000)
    data_documento: str | None = Field(description='Data principal (AAAA-MM-DD)', max_length=5000)
    tipo_data: str | None = Field(description='Natureza da data principal', max_length=5000)
    assinatura: str | None = Field(description='Data da assinatura (AAAA-MM-DD)', max_length=5000)
    pagamento: str | None = Field(description='Data do pagamento (AAAA-MM-DD)', max_length=5000)
    vigencia_inicio: str | None = Field(description='Início da vigência (AAAA-MM-DD)', max_length=5000)
    vigencia_fim: str | None = Field(description='Fim da vigência (AAAA-MM-DD)', max_length=5000)
    valor: str | None = Field(description='Valor principal em reais, decimal sem separador de milhar', max_length=5000)
    tipo_valor: str | None = Field(description='Natureza do valor: mensal, total, pago, estimado etc.', max_length=5000)
    objeto: str | None = Field(description='Objeto / descrição resumida', max_length=5000)


FieldName = Literal[
    'prefeitura',
    'orgao',
    'tipo',
    'numero',
    'credor',
    'cnpj_cpf',
    'data_documento',
    'tipo_data',
    'assinatura',
    'pagamento',
    'vigencia_inicio',
    'vigencia_fim',
    'valor',
    'tipo_valor',
    'objeto',
]


class Evidence(StrictSchema):
    campo: FieldName
    pagina: int = Field(ge=1, description='Página física do PDF, começando em 1')
    trecho: str = Field(description='Trecho literal que sustenta o campo')


class DocumentExtraction(StrictSchema):
    campos: DocumentFields
    evidencias: list[Evidence]
    alertas: list[str]


FIELDS = {name: field.description for name, field in DocumentFields.model_fields.items()}
