"""Consultas a otros servicios. Todas fallan cerradas: sin una respuesta clara, no se emite ni se valida.

- `ms-cuidadores`: si la autorización permite retirar, quién la pidió y la ficha de quien retira.
- `ms-estudiantes`: estado y curso al emitir (JWT) y la ficha del estudiante en la puerta (token interno).
- `ms-instituciones`: zona, holgura, horario del QR, hora de salida del curso y la puerta (JWT).
- `ms-identidades`: jornada y puerta asignada del guardia (JWT). El teléfono de esa respuesta se descarta.
  Si el pase es del padre, la foto de su documento se pide por la ruta interna y no se guarda.
  Al confirmar la entrega, esa misma ruta del padre se usa solo para saber su `usuario_id`.
  La cédula y los nombres de esa respuesta se descartan.

El cortacircuito solo cuenta fallos de red y HTTP 500 o más. Un 403, un 404 o un JSON mal formado
no lo abren: son respuestas, no una caída.
"""
import base64
import binascii
import json
import threading
from dataclasses import dataclass
from datetime import date, time, timedelta
from zoneinfo import ZoneInfo

import pybreaker
import urllib3
from django.conf import settings

# Un base64 más largo que esto no se decodifica ni se copia al texto del error.
_TOPE_FOTO = 8_000_000


class ServicioNoDisponible(Exception):
    """Otro servicio no responde, responde algo inesperado o no está configurado."""


class FotoNoEncontrada(Exception):
    """La ruta de la foto respondió 404. No es un corte del servicio ni abre el cortacircuito."""


class SinAcceso(Exception):
    """El otro servicio respondió que quien pregunta no puede ver ese dato."""


@dataclass(frozen=True)
class Verificacion:
    autorizacion_id: int
    estudiante_id: int
    cuidador_id: int
    tipo: str
    es_titular: bool
    perfil_id: int | None
    fecha_inicio: date | None
    fecha_fin: date | None
    puede_retirar: bool
    motivo: str
    solicitada_por_perfil_id: int


@dataclass(frozen=True)
class Estudiante:
    curso_id: int
    hora_salida_especial: time | None
    activo: bool


@dataclass(frozen=True)
class Foto:
    contenido: str
    tipo: str


@dataclass(frozen=True)
class FichaQuienRetira:
    autorizacion_id: int
    estudiante_id: int
    cuidador_id: int
    es_titular: bool
    nombres: str
    apellidos: str
    numero_documento: str
    foto: Foto | None


@dataclass(frozen=True)
class FichaEstudiante:
    estudiante_id: int
    nombres: str
    apellidos: str
    numero_documento: str
    curso_id: int
    hora_salida_especial: time | None
    activo: bool
    foto: Foto | None


@dataclass(frozen=True)
class Jornada:
    puerta_id: int
    inicio: time
    fin: time
    dias: frozenset[int]
    activa: bool


@dataclass(frozen=True)
class Puerta:
    puerta_id: int
    institucion_id: int
    activa: bool


@dataclass(frozen=True)
class Plantel:
    zona: ZoneInfo
    holgura: timedelta
    apertura: time
    margen: timedelta
    duracion_anticipada: timedelta


@dataclass(frozen=True)
class Retencion:
    """Plazo vigente de la foto de entrega. Lo lee el job; no se congela al registrar."""

    dias: int
    zona: ZoneInfo


class _Cliente:
    servicio = ""

    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url
        self._jwt = {"Authorization": f"Bearer {token}"}

    def _get(self, ruta: str, cabeceras: dict, campos: dict | None = None) -> dict | None:
        """El JSON de un 200, None si es 404. Un 403 es SinAcceso; lo demás, ServicioNoDisponible."""
        if not self._base_url:
            raise ServicioNoDisponible(f"La dirección de {self.servicio} no está configurada.")
        try:
            respuesta = _breaker(self.servicio).call(self._transportar, ruta, cabeceras, campos)
        except pybreaker.CircuitBreakerError as exc:
            raise ServicioNoDisponible(f"{self.servicio} no responde.") from exc
        if respuesta.status == 404:
            return None
        if respuesta.status == 403:
            raise SinAcceso(f"{self.servicio} respondió HTTP 403.")
        if respuesta.status != 200:
            raise ServicioNoDisponible(f"{self.servicio} respondió HTTP {respuesta.status}.")
        try:
            datos = json.loads(respuesta.data.decode("utf-8"))
        except ValueError as exc:
            raise self._inesperada() from exc
        if not isinstance(datos, dict):
            raise self._inesperada()
        return datos

    def _transportar(self, ruta: str, cabeceras: dict, campos: dict | None):
        """Solo red y HTTP 500 o más. Así un 403 o un JSON raro no abren el cortacircuito."""
        plazo = settings.DEPENDENCIAS_TIMEOUT_SECONDS
        try:
            respuesta = _pool().request(
                "GET",
                f"{self._base_url}{ruta}",
                fields=campos,
                headers={"Accept": "application/json", **cabeceras},
                timeout=urllib3.Timeout(connect=plazo, read=plazo),
                redirect=False,
            )
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            raise ServicioNoDisponible(f"{self.servicio} no responde.") from exc
        if respuesta.status >= 500:
            raise ServicioNoDisponible(f"{self.servicio} respondió HTTP {respuesta.status}.")
        return respuesta

    def _inesperada(self) -> ServicioNoDisponible:
        return ServicioNoDisponible(f"{self.servicio} devolvió una respuesta inesperada.")


class Cuidadores(_Cliente):
    servicio = "ms-cuidadores"

    def verificar(self, *, institucion_id: int, autorizacion_id: int) -> Verificacion | None:
        """None si la autorización no existe en ese plantel."""
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/cuidadores/internos/autorizaciones/{autorizacion_id}/verificacion/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
                {"institucion_id": str(institucion_id)},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            return None
        try:
            if _id(datos["autorizacion_id"]) != autorizacion_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            tipo = datos["tipo"]
            if tipo not in ("FIJO", "TEMPORAL"):
                raise ValueError
            return Verificacion(
                autorizacion_id=autorizacion_id,
                estudiante_id=_id(datos["estudiante_id"]),
                cuidador_id=_id(datos["cuidador_id"]),
                tipo=tipo,
                es_titular=datos["es_titular"] is True,
                perfil_id=None if datos["perfil_id"] is None else _id(datos["perfil_id"]),
                # Un temporal siempre trae su rango; sin él no se sabe hasta cuándo vale.
                fecha_inicio=date.fromisoformat(datos["fecha_inicio"]) if tipo == "TEMPORAL" else None,
                fecha_fin=date.fromisoformat(datos["fecha_fin"]) if tipo == "TEMPORAL" else None,
                puede_retirar=datos["puede_retirar"] is True,
                motivo=str(datos["motivo"]),
                solicitada_por_perfil_id=_id(datos["solicitada_por_perfil_id"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def ficha(self, *, institucion_id: int, autorizacion_id: int) -> FichaQuienRetira | None:
        """Nombres y cédula. La foto, solo si no es el titular. None si no existe. Sin teléfono ni correo."""
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/cuidadores/internos/autorizaciones/{autorizacion_id}/ficha/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
                {"institucion_id": str(institucion_id)},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            return None
        try:
            if _id(datos["autorizacion_id"]) != autorizacion_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            es_titular = datos["es_titular"] is True
            return FichaQuienRetira(
                autorizacion_id=autorizacion_id,
                estudiante_id=_id(datos["estudiante_id"]),
                cuidador_id=_id(datos["cuidador_id"]),
                es_titular=es_titular,
                nombres=_texto(datos["nombres"]),
                apellidos=_texto(datos["apellidos"]),
                numero_documento=_texto(datos["numero_documento"]),
                # La foto del titular no sale de esta ficha: vive en ms-identidades.
                foto=None if es_titular else _foto(datos.get("foto_documento")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def solicitada_por(self, autorizacion_id: int) -> int | None:
        """Perfil del padre que la pidió. None si el padre del token no la ve."""
        try:
            datos = self._get(f"/api/v1/cuidadores/autorizaciones/{autorizacion_id}/", self._jwt)
        except SinAcceso:
            return None
        if datos is None:
            return None
        try:
            return _id(datos["solicitada_por_perfil_id"])
        except (KeyError, ValueError) as exc:
            raise self._inesperada() from exc


class Estudiantes(_Cliente):
    servicio = "ms-estudiantes"

    def obtener(self, *, institucion_id: int, estudiante_id: int) -> Estudiante:
        """SinAcceso si quien pregunta no puede ver al estudiante o no existe en su plantel."""
        datos = self._get(f"/api/v1/estudiantes/{estudiante_id}/", self._jwt)
        if datos is None:
            raise SinAcceso("ms-estudiantes no encontró al estudiante.")
        try:
            if _id(datos["id"]) != estudiante_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            especial = datos["hora_salida_especial"]
            return Estudiante(
                curso_id=_id(datos["curso_id"]),
                hora_salida_especial=None if especial is None else _hora(especial),
                activo=datos["estado"] == "ACTIVO",
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def ficha(self, *, institucion_id: int, estudiante_id: int) -> FichaEstudiante | None:
        """Para la puerta. None si no existe en el plantel. Sin fecha de nacimiento ni clave de la foto."""
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/estudiantes/internos/{estudiante_id}/ficha/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
                {"institucion_id": str(institucion_id)},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            return None
        try:
            if _id(datos["id"]) != estudiante_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            especial = datos["hora_salida_especial"]
            return FichaEstudiante(
                estudiante_id=estudiante_id,
                nombres=_texto(datos["nombres"]),
                apellidos=_texto(datos["apellidos"]),
                numero_documento=_texto(datos["numero_documento"]),
                curso_id=_id(datos["curso_id"]),
                hora_salida_especial=None if especial is None else _hora(especial),
                activo=datos["estado"] == "ACTIVO",
                foto=_foto(datos.get("foto_documento")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def puede_ver_estudiante(self, *, institucion_id: int, estudiante_id: int) -> bool:
        """True si el padre del JWT tiene vínculo vigente. 403 y 404 son False. Una caída no se disfraza de no."""
        try:
            self.obtener(institucion_id=institucion_id, estudiante_id=estudiante_id)
        except SinAcceso:
            return False
        return True

    def vinculados(self, institucion_id: int) -> set[int]:
        """Ids con vínculo vigente. Si la lista no se completa, no devuelve un subconjunto."""
        ids: set[int] = set()
        for pagina in range(1, 21):
            try:
                datos = self._get(
                    "/api/v1/estudiantes/",
                    self._jwt,
                    {"page": str(pagina), "page_size": "100"},
                )
            except SinAcceso as exc:
                raise ServicioNoDisponible(str(exc)) from exc
            if datos is None or "results" not in datos or "next" not in datos:
                raise self._inesperada()
            try:
                filas = datos["results"]
                if not isinstance(filas, list):
                    raise ValueError
                for fila in filas:
                    if _id(fila["institucion_id"]) != institucion_id:
                        raise ValueError
                    ids.add(_id(fila["id"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise self._inesperada() from exc
            if datos["next"] is None:
                return ids
        raise ServicioNoDisponible("ms-estudiantes no entregó la lista completa.")


class Instituciones(_Cliente):
    servicio = "ms-instituciones"

    def plantel(self, institucion_id: int) -> Plantel:
        """SinAcceso si el plantel está suspendido o no existe."""
        datos = self._get("/api/v1/instituciones/mi-institucion/", self._jwt)
        if datos is None:
            raise SinAcceso("ms-instituciones no encontró el plantel.")
        try:
            holgura = datos["holgura_minutos"]
            if _id(datos["id"]) != institucion_id or type(holgura) is not int or not 15 <= holgura <= 45:
                raise ValueError
            apertura = _hora(datos["hora_apertura_qr"])
            if not time(5, 0) <= apertura <= time(10, 0):
                raise ValueError
            return Plantel(
                zona=ZoneInfo(datos["zona_horaria"]),
                holgura=timedelta(minutes=holgura),
                apertura=apertura,
                margen=timedelta(minutes=_minutos(datos["margen_previo_minutos"], 0, 30)),
                duracion_anticipada=timedelta(minutes=_minutos(datos["duracion_anticipada_minutos"], 5, 30)),
            )
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise self._inesperada() from exc

    def puerta(self, puerta_id: int, institucion_id: int) -> Puerta | None:
        """None si no existe. SinAcceso si quien pregunta no puede verla."""
        datos = self._get(f"/api/v1/instituciones/puertas/{puerta_id}/", self._jwt)
        if datos is None:
            return None
        try:
            if _id(datos["id"]) != puerta_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            if type(datos["activa"]) is not bool:
                raise ValueError
            return Puerta(puerta_id=puerta_id, institucion_id=institucion_id, activa=datos["activa"])
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def hora_salida(self, *, institucion_id: int, curso_id: int) -> time:
        datos = self._get(f"/api/v1/instituciones/cursos/{curso_id}/", self._jwt)
        try:
            # Un curso que no existe o ya no está activo no da una hora en la que confiar.
            if datos is None or datos["activo"] is not True:
                raise ValueError
            if _id(datos["id"]) != curso_id or _id(datos["institucion_id"]) != institucion_id:
                raise ValueError
            return _hora(datos["hora_salida"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ServicioNoDisponible(f"El curso {curso_id} no tiene una hora de salida utilizable.") from exc

    def retencion(self, institucion_id: int) -> Retencion | None:
        """None si el plantel no existe. Días fuera de 30–365 o zona inválida no se usan para borrar."""
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/instituciones/internos/{institucion_id}/retencion/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            return None
        try:
            dias = datos["retencion_foto_entrega_dias"]
            if type(dias) is not int or not 30 <= dias <= 365:
                raise ValueError
            return Retencion(dias=dias, zona=ZoneInfo(datos["zona_horaria"]))
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise self._inesperada() from exc


class Identidades(_Cliente):
    servicio = "ms-identidades"

    def mi_jornada(self) -> Jornada | None:
        """Puerta y jornada del guardia. None si no hay membresía activa. No conserva el teléfono."""
        datos = self._get("/api/v1/identidades/mi-perfil/", self._jwt)
        if datos is None:
            raise ServicioNoDisponible("ms-identidades no encontró el perfil.")
        membresia = datos.get("membresia")
        # null es la respuesta conocida: no hay membresía activa de ese rol en ese plantel.
        if membresia is None:
            return None
        if not isinstance(membresia, dict):
            raise self._inesperada()
        try:
            inicio, fin = _hora(membresia["hora_inicio"]), _hora(membresia["hora_fin"])
            # El modelo de identidades prohíbe un tramo que cruce la medianoche.
            if fin <= inicio:
                raise ValueError
            dias = membresia["dias_semana"]
            if (
                not isinstance(dias, list)
                or not dias
                or len(dias) != len(set(dias))
                or any(type(dia) is not int or not 1 <= dia <= 7 for dia in dias)
            ):
                raise ValueError
            return Jornada(
                puerta_id=_id(membresia["puerta_id"]),
                inicio=inicio,
                fin=fin,
                dias=frozenset(dias),
                activa=membresia.get("estado") == "ACTIVA",
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc


    def usuario_de_padre(self, *, perfil_id: int, institucion_id: int) -> int | None:
        """Cuenta del padre activo en ese plantel.

        None si el perfil no existe o no es un padre activo: la ruta responde 404 sin decir por qué.
        La respuesta también trae cédula y nombres; no se copian.
        """
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/identidades/internos/padres/{perfil_id}/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
                {"institucion_id": str(institucion_id)},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            return None
        try:
            if _id(datos["perfil_id"]) != perfil_id:
                raise ValueError
            return _id(datos["usuario_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise self._inesperada() from exc

    def foto_padre(self, *, perfil_id: int, institucion_id: int) -> Foto:
        """Imagen del documento del padre.

        404 es FotoNoEncontrada. Un 422 es una foto que no se puede leer: no abre el
        cortacircuito. Lo demás, ServicioNoDisponible.
        """
        if not settings.INTERNAL_SERVICE_TOKEN:
            raise ServicioNoDisponible("INTERNAL_SERVICE_TOKEN no está configurado.")
        try:
            datos = self._get(
                f"/api/v1/identidades/internos/padres/{perfil_id}/foto-documento/",
                {"X-Internal-Service-Token": settings.INTERNAL_SERVICE_TOKEN},
                {"institucion_id": str(institucion_id)},
            )
        except SinAcceso as exc:
            raise ServicioNoDisponible(str(exc)) from exc
        if datos is None:
            raise FotoNoEncontrada()
        try:
            foto = _foto(datos)
        except ValueError as exc:
            raise self._inesperada() from exc
        if foto is None or foto.tipo not in ("image/png", "image/jpeg"):
            raise self._inesperada()
        return foto


@dataclass(frozen=True)
class Dependencias:
    cuidadores: Cuidadores
    estudiantes: Estudiantes
    instituciones: Instituciones
    identidades: Identidades


def conectar(token: str) -> Dependencias:
    """Los cuatro servicios, con el JWT de quien hace la petición."""
    return Dependencias(
        cuidadores=Cuidadores(settings.MS_CUIDADORES_URL, token),
        estudiantes=Estudiantes(settings.MS_ESTUDIANTES_URL, token),
        instituciones=Instituciones(settings.MS_INSTITUCIONES_URL, token),
        identidades=Identidades(settings.MS_IDENTIDADES_URL, token),
    )


def _id(valor) -> int:
    # bool es subclase de int: True no es un id.
    if type(valor) is not int or valor < 1:
        raise ValueError("Id inválido.")
    return valor


def _hora(valor: str) -> time:
    hora = time.fromisoformat(valor)
    if hora.tzinfo is not None:
        raise ValueError("La hora es local, sin zona.")
    return hora


def _minutos(valor, minimo: int, maximo: int) -> int:
    if type(valor) is not int or not minimo <= valor <= maximo:
        raise ValueError("Minutos fuera de rango.")
    return valor


def _texto(valor) -> str:
    if not isinstance(valor, str) or not valor.strip() or len(valor) > 120:
        raise ValueError("Texto inválido.")
    return valor


def _foto(valor) -> Foto | None:
    """None si no hay foto. Rechaza un base64 enorme sin copiarlo al error."""
    if valor is None:
        return None
    if not isinstance(valor, dict):
        raise ValueError("La foto no tiene la forma esperada.")
    contenido, tipo = valor.get("contenido"), valor.get("tipo")
    if not isinstance(contenido, str) or not isinstance(tipo, str) or not tipo.startswith("image/"):
        raise ValueError("La foto no es utilizable.")
    if len(contenido) > _TOPE_FOTO or len(tipo) > 64:
        raise ValueError("La foto no es utilizable.")
    try:
        base64.b64decode(contenido, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("La foto no es utilizable.") from exc
    return Foto(contenido=contenido, tipo=tipo)


_candado = threading.Lock()
_http = None
_cortacircuitos: dict[str, pybreaker.CircuitBreaker] = {}


def _breaker(servicio: str) -> pybreaker.CircuitBreaker:
    with _candado:
        breaker = _cortacircuitos.get(servicio)
        if breaker is None:
            breaker = pybreaker.CircuitBreaker(fail_max=5, reset_timeout=30, name=servicio)
            _cortacircuitos[servicio] = breaker
        return breaker


def reiniciar_cortacircuitos() -> None:
    """Cada prueba empieza con los circuitos cerrados. En el proceso real no se llama."""
    with _candado:
        _cortacircuitos.clear()


def _pool() -> urllib3.PoolManager:
    global _http
    with _candado:
        if _http is None:
            _http = urllib3.PoolManager(num_pools=4, maxsize=10, retries=False)
        return _http
