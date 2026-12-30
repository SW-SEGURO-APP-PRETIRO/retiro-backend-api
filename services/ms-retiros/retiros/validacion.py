"""Validación en la puerta (BE-3.4).

Comprueba el rol fuera de aquí. Dentro: jornada, puerta, ventana y fichas, y solo entonces consume.
No registra el `Retiro`: eso es BE-3.5. Si una dependencia no responde, no se consume nada.
"""
import logging
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from retiros import avisos, consumo
from retiros.consumo import PaseRechazado
from retiros.emision import ConflictoPase, Modalidad, PermisoDenegado
from retiros.horario import Horario
from retiros.models import PaseQR, Retiro
from retiros.puertos import (
    Dependencias,
    FichaEstudiante,
    FichaQuienRetira,
    Foto,
    FotoNoEncontrada,
    Plantel,
    ServicioNoDisponible,
    SinAcceso,
    Verificacion,
)
from shared.drf_jwt import entero_positivo

logger = logging.getLogger(__name__)


class TodaviaNoEsHora(ConflictoPase):
    """El código es válido, pero la puerta aún no lo acepta. No se consume ni cuenta para las alertas."""


@dataclass(frozen=True)
class PersonaVisible:
    nombres: str
    apellidos: str
    numero_documento: str
    foto_documento: Foto | None


@dataclass(frozen=True)
class EstudianteVisible:
    estudiante_id: int
    nombres: str
    apellidos: str
    numero_documento: str
    foto_documento: Foto
    pendiente: bool


@dataclass(frozen=True)
class Resultado:
    pase_id: int
    tipo: str
    modalidad: str | None
    quien_retira: PersonaVisible
    estudiantes: list[EstudianteVisible]


def validar(guardia, codigo: str, *, puerta_id: int, deps: Dependencias, ip_origen: str | None = None) -> Resultado:
    """Devuelve la ficha descifrada solo para esta respuesta, o lanza el motivo del rechazo."""
    plantel = _exigir_turno(guardia, puerta_id, deps)
    try:
        pase = consumo.reconocer(guardia.institucion_id, codigo)
    except PaseRechazado:
        # El formato, un código ajeno o uno alterado sí cuentan. `consumir` audita y vuelve a lanzar.
        consumo.consumir(
            guardia, codigo, puerta_id=puerta_id, puerta_asignada_id=puerta_id, deps=deps, ip_origen=ip_origen
        )
        raise AssertionError("consumir debió rechazar el código")
    ahora = timezone.now()
    if consumo.clasificar(pase, ahora, plantel.zona) != "usar":
        # Vencido o repetido: el mensaje lo da el consumo, no «todavía no es hora».
        _consumir(guardia, codigo, puerta_id, deps, ip_origen)
        raise AssertionError("consumir debió rechazar el código")

    quien, fichas, horario = _fichas(pase, plantel, deps)
    _negar_si_no_se_puede_mostrar(guardia, pase, quien, fichas, puerta_id, ip_origen)
    autorizaciones = _autorizado_ahora(pase, horario.dia(ahora), deps)
    if autorizaciones is None:
        _consumir(guardia, codigo, puerta_id, deps, ip_origen)
        raise AssertionError("consumir debió rechazar el código")

    if _demasiado_temprano(pase, horario, ahora):
        _auditar(guardia, motivo="TODAVIA_NO_ES_HORA", puerta_id=puerta_id, pase_id=pase.pk, ip_origen=ip_origen)
        raise TodaviaNoEsHora("Todavía no es hora.")

    # Todavía no se consumió: si la foto del padre falla, el QR sigue vigente.
    # La verificación ya leída decide: no se vuelve a preguntar ni se descifra si no autoriza.
    foto_padre = _foto_del_padre(pase, autorizaciones, deps) if quien.es_titular else None
    if quien.es_titular and foto_padre is None:
        _auditar(guardia, motivo="FOTO_QUIEN_RETIRA", puerta_id=puerta_id, pase_id=pase.pk, ip_origen=ip_origen)
        raise PermisoDenegado("Falta la foto del documento de quien retira.")

    pase = _consumir(guardia, codigo, puerta_id, deps, ip_origen)
    dia = horario.dia(timezone.now())
    return _resultado(pase, quien, fichas, dia, foto_padre)


def _exigir_turno(guardia, puerta_id: int, deps: Dependencias) -> Plantel:
    """Jornada y puerta, antes de mirar el código. Fuera de turno no se consume ni se alerta."""
    try:
        jornada = deps.identidades.mi_jornada()
        plantel = deps.instituciones.plantel(guardia.institucion_id)
        puerta = deps.instituciones.puerta(puerta_id, guardia.institucion_id)
    except SinAcceso as exc:
        raise PermisoDenegado("No puede validar en esta puerta.") from exc
    if jornada is None or not jornada.activa or puerta is None or not puerta.activa:
        raise PermisoDenegado("No puede validar en esta puerta.")
    local = timezone.now().astimezone(plantel.zona)
    if local.isoweekday() not in jornada.dias or not jornada.inicio <= local.time() <= jornada.fin:
        raise PermisoDenegado("Fuera de su jornada.")
    if puerta_id != jornada.puerta_id:
        raise PermisoDenegado("Esta no es su puerta asignada.")
    return plantel


def _fichas(pase: PaseQR, plantel: Plantel, deps: Dependencias):
    filas = list(pase.estudiantes.order_by("estudiante_id"))
    if not filas:
        raise ServicioNoDisponible(f"El pase {pase.pk} no tiene estudiantes.")
    quien = None
    fichas: list[FichaEstudiante] = []
    horas = []
    for fila in filas:
        ficha_quien = deps.cuidadores.ficha(institucion_id=pase.institucion_id, autorizacion_id=fila.autorizacion_id)
        ficha = deps.estudiantes.ficha(institucion_id=pase.institucion_id, estudiante_id=fila.estudiante_id)
        if ficha_quien is None or ficha is None:
            raise ServicioNoDisponible(f"No hay ficha para el pase {pase.pk}.")
        if (ficha_quien.cuidador_id, ficha_quien.estudiante_id) != (pase.cuidador_id, fila.estudiante_id):
            raise ServicioNoDisponible(f"La autorización {fila.autorizacion_id} no coincide con el pase {pase.pk}.")
        if ficha.estudiante_id != fila.estudiante_id:
            raise ServicioNoDisponible(f"La ficha del estudiante no coincide con el pase {pase.pk}.")
        if quien is None:
            quien = ficha_quien
        elif (quien.cuidador_id, quien.nombres, quien.apellidos, quien.numero_documento, quien.es_titular) != (
            ficha_quien.cuidador_id, ficha_quien.nombres, ficha_quien.apellidos,
            ficha_quien.numero_documento, ficha_quien.es_titular,
        ):
            raise ServicioNoDisponible(f"El pase {pase.pk} mezcla a más de una persona que retira.")
        hora = ficha.hora_salida_especial
        if hora is None:
            hora = deps.instituciones.hora_salida(institucion_id=pase.institucion_id, curso_id=ficha.curso_id)
        horas.append(hora)
        fichas.append(ficha)
    if len(set(horas)) != 1:
        # Horas distintas no caben en un solo pase: no se consume.
        raise ServicioNoDisponible(f"Los estudiantes del pase {pase.pk} no comparten la hora de salida.")
    horario = Horario(
        zona=plantel.zona,
        hora_salida=horas[0],
        holgura=plantel.holgura,
        apertura_hora=plantel.apertura,
        margen=plantel.margen,
        duracion_anticipada=plantel.duracion_anticipada,
    )
    return quien, fichas, horario


def _negar_si_no_se_puede_mostrar(guardia, pase, quien: FichaQuienRetira, fichas, puerta_id, ip_origen) -> None:
    if any(not ficha.activo for ficha in fichas):
        _auditar(guardia, motivo="ESTUDIANTE_INACTIVO", puerta_id=puerta_id, pase_id=pase.pk, ip_origen=ip_origen)
        raise PermisoDenegado("El estudiante no está activo.")
    if any(ficha.foto is None for ficha in fichas):
        _auditar(guardia, motivo="FOTO_ESTUDIANTE", puerta_id=puerta_id, pase_id=pase.pk, ip_origen=ip_origen)
        raise PermisoDenegado("Falta la foto del documento del estudiante.")
    if not quien.es_titular and quien.foto is None:
        _auditar(guardia, motivo="FOTO_QUIEN_RETIRA", puerta_id=puerta_id, pase_id=pase.pk, ip_origen=ip_origen)
        raise PermisoDenegado("Falta la foto del documento de quien retira.")


def _autorizado_ahora(pase: PaseQR, dia, deps: Dependencias) -> list[Verificacion] | None:
    """None cuando el consumo debe decir el motivo de la autorización, no «todavía no es hora».

    El rango de fechas solo aplica al QR estático. En el dinámico basta `puede_retirar`:
    si ya está revocado, decir que todavía no es hora le haría creer al guardia que más tarde sí.
    La lista es la misma lectura que usa la foto del padre: no se vuelve a pedir para descifrar.
    """
    estatico = pase.tipo == PaseQR.Tipo.ESTATICO
    actuales: list[Verificacion] = []
    for estudiante_id, autorizacion_id in pase.estudiantes.values_list("estudiante_id", "autorizacion_id"):
        actual = deps.cuidadores.verificar(institucion_id=pase.institucion_id, autorizacion_id=autorizacion_id)
        if actual is None or not actual.puede_retirar or (
            estatico and not actual.fecha_inicio <= dia <= actual.fecha_fin
        ):
            return None
        if (actual.cuidador_id, actual.estudiante_id) != (pase.cuidador_id, estudiante_id):
            raise ServicioNoDisponible(f"La autorización {autorizacion_id} no coincide con el pase {pase.pk}.")
        actuales.append(actual)
    return actuales


def _demasiado_temprano(pase: PaseQR, horario: Horario, ahora: datetime) -> bool:
    """La anticipada se acepta durante su sesión. El fin firmado no se alarga si el colegio atrasa la salida."""
    if pase.tipo == PaseQR.Tipo.DINAMICO and pase.sesion.modalidad == Modalidad.ANTICIPADA:
        return False
    dia = horario.dia(ahora)
    inicio = horario.inicio_aceptacion(dia)
    fin = _fin_firmado(pase, ahora, horario)
    # Pasado el fin firmado, el mensaje lo da el consumo. Antes de ese fin, el margen nuevo sí niega.
    if ahora >= fin:
        return False
    return ahora < inicio


def _fin_firmado(pase: PaseQR, ahora: datetime, horario: Horario) -> datetime:
    if pase.tipo == PaseQR.Tipo.DINAMICO:
        return pase.sesion.expira_en
    limite = pase.expira_en.astimezone(horario.zona).time()
    return min(pase.expira_en, datetime.combine(horario.dia(ahora), limite, tzinfo=horario.zona))


def _consumir(guardia, codigo: str, puerta_id: int, deps: Dependencias, ip_origen: str | None) -> PaseQR:
    return consumo.consumir(
        guardia, codigo, puerta_id=puerta_id, puerta_asignada_id=puerta_id, deps=deps, ip_origen=ip_origen
    )


def _foto_del_padre(pase: PaseQR, autorizaciones: list[Verificacion], deps: Dependencias) -> Foto | None:
    """None si identidades responde 404. Si no responde o la foto no se lee, no vuelve.

    Usa la verificación que ya autorizó el pase. Si esa lectura dice que no puede retirar,
    o el estudiante no es el del pase, no se pide la foto.
    """
    if not autorizaciones:
        raise ServicioNoDisponible(f"El pase {pase.pk} no tiene estudiantes.")
    esperados = dict(pase.estudiantes.values_list("estudiante_id", "autorizacion_id"))
    perfiles: set[int] = set()
    for actual in autorizaciones:
        if (
            not actual.puede_retirar
            or not actual.es_titular
            or actual.perfil_id is None
            or actual.cuidador_id != pase.cuidador_id
            or esperados.get(actual.estudiante_id) != actual.autorizacion_id
        ):
            raise ServicioNoDisponible(f"No hay perfil del padre para el pase {pase.pk}.")
        perfiles.add(actual.perfil_id)
    if len(perfiles) != 1:
        raise ServicioNoDisponible(f"No hay perfil del padre para el pase {pase.pk}.")
    try:
        return deps.identidades.foto_padre(perfil_id=perfiles.pop(), institucion_id=pase.institucion_id)
    except FotoNoEncontrada:
        return None


def _resultado(
    pase: PaseQR, quien: FichaQuienRetira, fichas: list[FichaEstudiante], dia, foto_padre: Foto | None,
) -> Resultado:
    entregados = set(
        Retiro.objects.filter(
            institucion_id=pase.institucion_id, fecha_local=dia, estudiante_id__in=[f.estudiante_id for f in fichas]
        ).values_list("estudiante_id", flat=True)
    )
    return Resultado(
        pase_id=pase.pk,
        tipo=pase.tipo,
        modalidad=pase.sesion.modalidad if pase.sesion_id else None,
        quien_retira=PersonaVisible(
            nombres=quien.nombres,
            apellidos=quien.apellidos,
            numero_documento=quien.numero_documento,
            foto_documento=foto_padre if quien.es_titular else quien.foto,
        ),
        estudiantes=[
            EstudianteVisible(
                estudiante_id=ficha.estudiante_id,
                nombres=ficha.nombres,
                apellidos=ficha.apellidos,
                numero_documento=ficha.numero_documento,
                foto_documento=ficha.foto,
                pendiente=ficha.estudiante_id not in entregados,
            )
            for ficha in fichas
        ],
    )


def _auditar(guardia, *, motivo: str, puerta_id: int, pase_id: int, ip_origen: str | None) -> None:
    """Bitácora sin sumar a las alertas de 3 y 5."""
    guardia_perfil_id = entero_positivo(guardia.perfil_id)
    logger.warning(
        "Código rechazado: motivo=%s pase_id=%s institucion_id=%s puerta_id=%s guardia_perfil_id=%s",
        motivo, pase_id, guardia.institucion_id, puerta_id, guardia_perfil_id,
    )
    avisos.auditar_rechazo(
        institucion_id=guardia.institucion_id,
        motivo=motivo,
        puerta_id=puerta_id,
        guardia_perfil_id=guardia_perfil_id,
        pase_id=pase_id,
        ip_origen=ip_origen,
        alterado=False,
    )


