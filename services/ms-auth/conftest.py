"""Conjuntos de Redis para el `RedisFalso` de `tests/conftest.py`: los usa la suspensión de planteles."""
from tests.conftest import RedisFalso


def _sadd(self, clave, *valores):
    self.datos[clave] = (self.smembers(clave) | {str(v) for v in valores}, float("inf"))


def _srem(self, clave, *valores):
    self.datos[clave] = (self.smembers(clave) - {str(v) for v in valores}, float("inf"))


RedisFalso.sadd = _sadd
RedisFalso.srem = _srem
RedisFalso.smembers = lambda self, clave: set(self.get(clave) or ())
RedisFalso.sismember = lambda self, clave, valor: int(str(valor) in self.smembers(clave))
