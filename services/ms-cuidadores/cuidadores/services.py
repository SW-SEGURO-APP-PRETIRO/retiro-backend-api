"""Registro de cuidadores fijos y temporales (BE-2.4).

El plantel sale de `actor.institucion_id`, que viene del JWT. La autorización para retirar a
un estudiante, con su cupo, estados y firma, está en `autorizaciones.py`.
"""
import hashlib
import hmac
import logging
import time
import unicodedata
import uuid
from contextlib import contextmanager
from typing import Protocol

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import Error as ErrorDeBase
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from cuidadores.firma import firma_valida, firmar
from cuidadores.fotos import cifrar_png
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from shared.event_bus import publicar_evento_auditoria

logger = logging.getLogger(__name__)
Estado = PropuestaFijo.Estado


class PermisoDenegado(Exception):
    """El actor no puede realizar la operación."""


class ReautenticacionRequerida(PermisoDenegado):
    """Falta `step_up: true` en el token."""


class CuentaNoCreada(Exception):
    """No se puede crear la cuenta del fijo: falta su correo o la respuesta no es coherente."""


class ConflictoDatos(Exception):
    """Los datos del fijo no coinciden entre padres: el colegio debe resolverlo antes."""


class PropuestaNoEncontrada(Exception):
    """No hay un conflicto abierto con ese id en el plantel del actor."""


class Almacen(Protocol):
    """Almacenamiento de objetos cifrados. MinIO se conecta con BE-5.2."""

    def guardar(self, key: str, data: bytes) -> None: ...

    def obtener(self, key: str) -> bytes: ...

    def eliminar(self, key: str) -> None: ...


class Cuentas(Protocol):
    """Alta de la cuenta del fijo: `puertos.CuentasHttp` la pide a `ms-identidades`, que la crea en `ms-auth`.

    Debe crear el `Usuario` con una clave temporal de cambio obligatorio, el `PerfilPersona` y
    la membresía `CUIDADOR_FIJO`, y enviar la clave al correo. Devuelve el `perfil_id`. Repetir
    la llamada con la misma cédula y el mismo plantel devuelve el mismo perfil sin otra cuenta. Si la cuenta
    existe con otro correo, debe fallar: devolverla entregaría el cuidador a otra persona.
    """

    def crear_cuenta_fijo(
        self, *, institucion_id: int, cedula: str, nombres: str, apellidos: str, correo: str
    ) -> int: ...


@transaction.atomic
def registrar_fijo(
    actor, *, cedula: str, nombres: str, apellidos: str, correo: str, foto, almacen: Almacen
) -> Cuidador:
    """Registra al fijo, sin cuenta ni perfil: se crean cuando el colegio lo aprueba.

    Si otro padre ya registró a esa persona en el plantel, devuelve la misma fila sin cambiarla.
    Cada padre deja su `PropuestaFijo`; si el nombre o el correo difieren, queda en conflicto.
    La respuesta es igual en los dos casos: avisar revelaría que la cédula ya está registrada.
    """
    cuidador = _preparar(actor, Cuidador.Tipo.FIJO, cedula, nombres, apellidos)
    correo = _validar_correo(correo)
    cifrada = cifrar_png(foto)
    # `_guardar_con_foto` puede fallar por otra petición; los datos de este padre se conservan.
    datos = {"nombres": cuidador.nombres, "apellidos": cuidador.apellidos}
    fijos = Cuidador.objects.select_for_update().filter(
        institucion_id=cuidador.institucion_id, cedula=cuidador.cedula, tipo=Cuidador.Tipo.FIJO, es_titular=False
    )
    existente = fijos.first()
    if existente is None:
        try:
            _guardar_con_foto(cuidador, cifrada, almacen)
            existente = cuidador
        except IntegrityError:
            # Otra petición registró a la misma persona después de la consulta anterior.
            # Si fue otra restricción, no hay fila que devolver: se conserva el error original.
            existente = fijos.first()
            if existente is None:
                raise
    _guardar_propuesta(actor, existente, datos, correo, cifrada, almacen)
    return existente


@transaction.atomic
def registrar_temporal(actor, *, cedula: str, nombres: str, apellidos: str, foto, almacen: Almacen) -> Cuidador:
    """Registra al temporal. Cada registro es una fila nueva: no tiene cuenta que reutilizar."""
    cuidador = _preparar(actor, Cuidador.Tipo.TEMPORAL, cedula, nombres, apellidos)
    _guardar_con_foto(cuidador, cifrar_png(foto), almacen)
    return cuidador


def exigir_sin_conflicto(cuidador: Cuidador, perfil_id: int) -> None:
    """Se llama antes de aprobar la solicitud que hizo `perfil_id` para este fijo.

    Mientras no hay cuenta, cualquier conflicto abierto la bloquea: el dato falso puede ser el
    primero. Con cuenta, solo se bloquea al padre cuyos datos difieren; así nadie puede dejar
    sin efecto las autorizaciones de otro.
    """
    ultima = cuidador.propuestas.filter(solicitada_por_perfil_id=perfil_id).order_by("-pk").first()
    if ultima is None or ultima.estado != Estado.VALIDA or (cuidador.perfil_id is None and en_conflicto(cuidador)):
        raise ConflictoDatos("Los datos del cuidador fijo están en conflicto.")


def activar_fijo(cuidador_id: int, *, cuentas: Cuentas) -> Cuidador:
    """Crea la cuenta del fijo al aprobarlo y guarda su `perfil_id`. Si ya la tiene, no hace nada.

    No crea la cuenta con un conflicto abierto. Se llama fuera de toda transacción que bloquee
    filas: la llamada a otros servicios puede tardar. Si falla, el correo se conserva y se puede
    reintentar. La firma de las autorizaciones incluye el perfil: al guardarlo se vuelven a
    firmar, salvo las alteradas.
    """
    cuidador = Cuidador.objects.get(pk=cuidador_id)
    if cuidador.tipo != Cuidador.Tipo.FIJO or cuidador.es_titular:
        raise CuentaNoCreada("Solo un cuidador fijo recibe una cuenta.")
    if cuidador.perfil_id is not None:
        return cuidador
    if en_conflicto(cuidador):
        raise ConflictoDatos("Los datos del cuidador fijo están en conflicto.")
    # Todas las válidas tienen el mismo correo.
    propuesta = cuidador.propuestas.filter(estado=Estado.VALIDA).exclude(correo_cifrado="").order_by("pk").first()
    if propuesta is None:
        raise CuentaNoCreada("Falta el correo del cuidador fijo.")
    perfil_id = cuentas.crear_cuenta_fijo(
        institucion_id=cuidador.institucion_id,
        cedula=cuidador.cedula,
        nombres=cuidador.nombres,
        apellidos=cuidador.apellidos,
        correo=descifrar_correo(propuesta),
    )
    # bool es subclase de int, y "7" o 7.0 no son ids: guardarlos entregaría el cuidador a otro perfil.
    if type(perfil_id) is not int or perfil_id <= 0:
        raise CuentaNoCreada("La cuenta del cuidador fijo devolvió un perfil inválido.")
    return _reintentar(lambda: _guardar_cuenta(cuidador_id, perfil_id, propuesta.correo_huella))


def _guardar_cuenta(cuidador_id: int, perfil_id: int, correo_huella: str) -> Cuidador:
    try:
        with transaction.atomic():
            _ceder_en_bloqueos(True)
            cuidador = Cuidador.objects.select_for_update().get(pk=cuidador_id)
            validas = cuidador.propuestas.filter(estado=Estado.VALIDA)
            if not validas.filter(correo_huella=correo_huella).exists():
                # El colegio aceptó otros datos mientras se creaba la cuenta.
                logger.error("La cuenta del cuidador %s se creó con datos ya descartados", cuidador.pk)
                raise CuentaNoCreada("Los datos del cuidador fijo cambiaron al crear su cuenta.")
            if cuidador.perfil_id is None:
                _guardar_perfil(cuidador, perfil_id)
            elif cuidador.perfil_id != perfil_id:
                # Dos aprobaciones a la vez recibieron perfiles distintos: `Cuentas` no fue idempotente.
                raise CuentaNoCreada("La cuenta del cuidador fijo no coincide con la ya registrada.")
            validas.update(correo_cifrado="")
        return cuidador
    finally:
        _ceder_en_bloqueos(False)


def _ceder_en_bloqueos(ceder: bool) -> None:
    """Si SQL Server detecta un bloqueo mutuo, que pierda esta transacción y no la de un usuario.

    Volver a firmar recorre autorizaciones de varios estudiantes sin tomar su turno.
    """
    if connection.vendor == "microsoft":
        with connection.cursor() as cursor:
            cursor.execute(f"SET DEADLOCK_PRIORITY {'LOW' if ceder else 'NORMAL'}")


def _reintentar(funcion, intentos: int = 5):
    """Repite una transacción que SQL Server eligió como víctima de un bloqueo mutuo."""
    for intento in range(1, intentos + 1):
        try:
            return funcion()
        except ErrorDeBase as exc:
            if intento == intentos or not _es_bloqueo_mutuo(exc):
                raise
            logger.warning("Bloqueo mutuo al guardar la cuenta del fijo; intento %s", intento)
            time.sleep(0.05 * intento)


def _es_bloqueo_mutuo(exc: Exception) -> bool:
    # SQLSTATE 40001 / error 1205 de SQL Server.
    return "40001" in str(exc) or "(1205)" in str(exc)


def _guardar_perfil(cuidador: Cuidador, perfil_id: int) -> None:
    filas = list(AutorizacionCuidador.objects.select_for_update().filter(cuidador=cuidador))
    for fila in filas:
        fila.cuidador = cuidador
    # Se comprueban antes del cambio: una fila alterada no se vuelve a firmar y sigue inválida.
    validas = [fila for fila in filas if firma_valida(fila)]
    cuidador.perfil_id = perfil_id
    cuidador.save(update_fields=["perfil_id"])
    for fila in validas:
        fila.firma_hmac = firmar(fila)
        fila.save(update_fields=["firma_hmac"])
    if len(validas) < len(filas):
        logger.error("Autorizaciones con firma inválida del cuidador %s: no se vuelven a firmar", cuidador.pk)


@transaction.atomic
def resolver_conflicto(
    actor, propuesta_id: int, *, aceptar: bool, almacen: Almacen, ip_origen: str | None = None
) -> PropuestaFijo:
    """El colegio decide, tras verificar a la persona, si los datos en conflicto son los correctos.

    Al aceptar, reemplazan a los anteriores y las propuestas que los tenían se descartan. Si el
    fijo ya tiene cuenta no se puede aceptar: primero hay que bloquearla y corregirla en `ms-auth`.
    """
    exigir(actor, "ADMIN_ESCOLAR")
    abiertas = PropuestaFijo.objects.filter(
        pk=propuesta_id, cuidador__institucion_id=actor.institucion_id, estado=Estado.CONFLICTO
    )
    cuidador_id = abiertas.values_list("cuidador_id", flat=True).first()
    # Se bloquea primero el cuidador, igual que al registrar.
    cuidador = Cuidador.objects.select_for_update().filter(pk=cuidador_id).first()
    propuesta = abiertas.select_for_update().first()
    if cuidador is None or propuesta is None:
        raise PropuestaNoEncontrada("El conflicto no existe.")
    if aceptar and cuidador.perfil_id is not None:
        raise ConflictoDatos("El cuidador ya tiene cuenta: hay que corregirla antes de aceptar otros datos.")

    if aceptar:
        for anterior in cuidador.propuestas.filter(estado=Estado.VALIDA):
            _cerrar(anterior, Estado.DESCARTADA, actor)
        fotos = [cuidador.foto_documento_key]
        cuidador.nombres, cuidador.apellidos = propuesta.nombres, propuesta.apellidos
        cuidador.foto_documento_key = propuesta.foto_documento_key
        cuidador.save(update_fields=["nombres", "apellidos", "foto_documento_key"])
        _cerrar(propuesta, Estado.VALIDA, actor)
        for otra in cuidador.propuestas.filter(estado=Estado.CONFLICTO):
            if _mismos_datos(otra, propuesta) and otra.correo_huella == propuesta.correo_huella:
                fotos.append(otra.foto_documento_key)
                _cerrar(otra, Estado.VALIDA, actor)
    else:
        fotos = [propuesta.foto_documento_key]
        _cerrar(propuesta, Estado.DESCARTADA, actor)
    _borrar_fotos_al_confirmar(fotos, almacen)
    _auditar_al_confirmar(actor, "cuidador.conflicto_resuelto", propuesta, ip_origen, aceptada=aceptar)
    return propuesta


def asegurar_titular(*, institucion_id: int, perfil_id: int, cedula: str, nombres: str, apellidos: str) -> Cuidador:
    """Devuelve el cuidador que representa al propio padre y lo crea si no existe.

    No crea cuenta ni guarda foto: usa las del padre. Se llama al vincularlo con un
    estudiante, con datos de `ms-identidades` y nunca del cuerpo de una petición.
    """
    titular = Cuidador(
        institucion_id=institucion_id,
        tipo=Cuidador.Tipo.FIJO,
        perfil_id=perfil_id,
        es_titular=True,
        cedula=cedula,
        nombres=nombres,
        apellidos=apellidos,
    )
    titular.full_clean(validate_unique=False, validate_constraints=False)
    existente = _titular_existente(institucion_id, perfil_id)
    if existente is not None:
        return existente
    try:
        with transaction.atomic():
            titular.save()
    except IntegrityError:
        # Otro vínculo del mismo padre creó el pase después de la consulta anterior. Si la fila
        # no aparece, el error es otro y no se oculta.
        existente = _titular_existente(institucion_id, perfil_id)
        if existente is None:
            raise
        return existente
    return titular


def _titular_existente(institucion_id: int, perfil_id: int) -> Cuidador | None:
    return Cuidador.objects.filter(institucion_id=institucion_id, perfil_id=perfil_id, es_titular=True).first()


def exigir(actor, *roles: str) -> None:
    """Exige uno de los roles, un plantel en el token y `step_up`."""
    if actor.rol not in roles or not actor.institucion_id:
        raise PermisoDenegado("Su rol no permite esta operación.")
    if actor.step_up is not True:
        raise ReautenticacionRequerida("La operación exige reautenticación.")


def _preparar(actor, tipo: str, cedula: str, nombres: str, apellidos: str) -> Cuidador:
    exigir(actor, "PADRE")
    cuidador = Cuidador(
        institucion_id=actor.institucion_id,
        tipo=tipo,
        cedula=cedula.strip(),
        nombres=nombres.strip(),
        apellidos=apellidos.strip(),
    )
    cuidador.full_clean(validate_unique=False, validate_constraints=False)
    return cuidador


def _validar_correo(correo: str) -> str:
    correo = (correo or "").strip()
    try:
        EmailValidator()(correo)
    except ValidationError as exc:
        raise ValidationError({"correo": "Correo inválido."}) from exc
    if len(correo) > 254:
        raise ValidationError({"correo": "El correo supera los 254 caracteres."})
    return correo


def _guardar_propuesta(actor, cuidador: Cuidador, datos: dict, correo: str, cifrada: bytes, almacen: Almacen) -> None:
    """Guarda los datos de este padre y los compara con los válidos. `cuidador` ya está bloqueado."""
    propuesta = PropuestaFijo(
        cuidador=cuidador, solicitada_por_perfil_id=int(actor.perfil_id), correo_huella=_huella(correo), **datos
    )
    referencia = cuidador.propuestas.filter(estado=Estado.VALIDA).order_by("pk").first()
    if referencia is None:
        # Sin referencia solo se acepta la primera. En cualquier otro caso decide el colegio.
        coincide = cuidador.perfil_id is None and not cuidador.propuestas.exists()
    else:
        coincide = hmac.compare_digest(referencia.correo_huella, propuesta.correo_huella)
    coincide = coincide and _mismos_datos(cuidador, propuesta)

    # Un padre tiene un solo conflicto abierto: el nuevo reemplaza al suyo, nunca al de otro.
    propias = cuidador.propuestas.filter(solicitada_por_perfil_id=propuesta.solicitada_por_perfil_id)
    abiertas = propias.filter(estado=Estado.CONFLICTO)
    _borrar_fotos_al_confirmar(list(abiertas.values_list("foto_documento_key", flat=True)), almacen)
    abiertas.delete()

    if not coincide or cuidador.perfil_id is None:
        propuesta.correo_cifrado = _fernet().encrypt(correo.encode()).decode()
    if coincide:
        propias.filter(estado=Estado.VALIDA).delete()
        propuesta.estado = Estado.VALIDA
        propuesta.save()
        if not cuidador.foto_documento_key:
            # La foto anterior se borró al terminar todas sus autorizaciones.
            _guardar_con_foto(cuidador, cifrada, almacen)
        return
    propuesta.estado = Estado.CONFLICTO
    _guardar_con_foto(propuesta, cifrada, almacen)
    _auditar_al_confirmar(actor, "cuidador.conflicto_datos", propuesta)


def en_conflicto(cuidador: Cuidador) -> bool:
    return cuidador.propuestas.filter(estado=Estado.CONFLICTO).exists()


def _mismos_datos(uno, otro) -> bool:
    return _normalizar(f"{uno.nombres} {uno.apellidos}") == _normalizar(f"{otro.nombres} {otro.apellidos}")


def _normalizar(texto: str) -> str:
    """Sin tildes, mayúsculas ni espacios de más: esas diferencias no son un conflicto."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    return " ".join(sin_tildes.casefold().split())


def descifrar_correo(propuesta: PropuestaFijo) -> str | None:
    """Solo para crear la cuenta o para que el colegio lo verifique. `None` si ya se borró."""
    if not propuesta.correo_cifrado:
        return None
    return _fernet().decrypt(propuesta.correo_cifrado.encode()).decode()


def _huella(correo: str) -> str:
    llave = settings.FERNET_KEY.encode()
    return hmac.new(llave, b"correo-fijo:v1:" + correo.casefold().encode(), hashlib.sha256).hexdigest()


def _cerrar(propuesta: PropuestaFijo, estado: str, actor) -> None:
    propuesta.estado = estado
    propuesta.foto_documento_key = ""
    if estado == Estado.DESCARTADA:
        propuesta.correo_cifrado = ""
    propuesta.resuelta_por_id = int(actor.id)
    propuesta.resuelta_en = timezone.now()
    propuesta.save()


def _borrar_fotos_al_confirmar(keys: list[str], almacen: Almacen) -> None:
    def borrar():
        for key in filter(None, keys):
            try:
                almacen.eliminar(key)
            except Exception:
                logger.exception("Quedó una foto sin registro: %s", key)

    transaction.on_commit(borrar)


def _auditar_al_confirmar(
    actor, tipo: str, propuesta: PropuestaFijo, ip_origen: str | None = None, **detalle
) -> None:
    # Solo identificadores: ni nombres, ni cédula, ni correo.
    evento = {
        "institucion_id": int(actor.institucion_id),
        "categoria": "OPERATIVA",
        "tipo": tipo,
        "actor_id": int(actor.id),
        "ip_origen": ip_origen,
        "detalle": {"cuidador_id": propuesta.cuidador_id, "propuesta_id": propuesta.pk, **detalle},
    }
    transaction.on_commit(lambda: publicar_evento_auditoria(**evento))


def _fernet() -> Fernet:
    return Fernet(settings.FERNET_KEY)


def _guardar_con_foto(fila: Cuidador | PropuestaFijo, cifrada: bytes, almacen: Almacen) -> None:
    plantel = fila.institucion_id if isinstance(fila, Cuidador) else fila.cuidador.institucion_id
    with _foto_guardada(plantel, cifrada, almacen) as key, transaction.atomic():
        fila.foto_documento_key = key
        fila.save()


@contextmanager
def _foto_guardada(institucion_id: int, cifrada: bytes, almacen: Almacen):
    """Guarda la foto y la borra si la fila no llega a guardarse."""
    # Clave aleatoria: no revela la cédula ni el nombre.
    key = f"instituciones/{institucion_id}/cuidadores/{uuid.uuid4().hex}.fernet"
    almacen.guardar(key, cifrada)
    try:
        yield key
    except Exception:
        try:
            almacen.eliminar(key)
        except Exception:
            logger.exception("Quedó una foto sin registro: %s", key)
        raise
