from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser


class JSONAcotado(JSONParser):
    """Un JSON con miles de niveles agota la recursión de Python: es un cuerpo inválido, no un 500."""

    def parse(self, stream, media_type=None, parser_context=None):
        try:
            return super().parse(stream, media_type, parser_context)
        except RecursionError as exc:
            raise ParseError from exc
