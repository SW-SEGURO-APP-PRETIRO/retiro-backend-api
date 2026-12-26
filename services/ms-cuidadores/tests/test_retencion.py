from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from cuidadores import autorizaciones as a
from cuidadores import puertos, retencion
from cuidadores.firma import firma_valida
from cuidadores.models import AutorizacionCuidador, Cuidador, PropuestaFijo
from tests.conftest import VINCULOS, actor, cedula, subida
from tests.test_autorizaciones import ADMIN, PADRE, Vinculos6, aprobar, titular

pytestmark = pytest.mark.django_db


def aplicar(almacen):
    return retencion.aplicar(almacen=almacen)


def pasar(monkeypatch, dias):
    ahora = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: ahora + timedelta(days=dias))


def foto(cuidador_id):
    return Cuidador.objects.get(pk=cuidador_id).foto_documento_key


def test_se_conserva_mientras_haya_una_pendiente_o_vigente(solicitar, temporal, almacen):
    pendiente, vigente = solicitar(1), aprobar(solicitar(2))
    temporal_ = temporal(3, fin=2)
    resultado = aplicar(almacen)
    assert (resultado.completadas, resultado.fotos_borradas, resultado.fallos) == (0, 0, 0)
    assert len(almacen.objetos) == 3
    assert all(foto(f.cuidador_id) for f in (pendiente, vigente, temporal_))


def test_se_borra_al_revocar_o_rechazar_todas(solicitar, temporal, almacen):
    rechazada = a.rechazar(ADMIN, solicitar(1).pk)
    revocada = temporal(2)
    a.revocar(PADRE, revocada.pk, vinculos=VINCULOS)
    assert PropuestaFijo.objects.exclude(correo_cifrado="").exists()
    resultado = aplicar(almacen)
    assert resultado.fotos_borradas == 2
    assert not almacen.objetos
    assert foto(rechazada.cuidador_id) == foto(revocada.cuidador_id) == ""
    # El correo del fijo que nunca recibió cuenta también se borra.
    assert not PropuestaFijo.objects.exclude(correo_cifrado="").exists()
    assert PropuestaFijo.objects.get().correo_huella


def test_el_temporal_vencido_se_completa_y_pierde_la_foto(temporal, almacen, monkeypatch):
    fila = temporal(1, fin=1)
    pasar(monkeypatch, 1)
    assert aplicar(almacen).completadas == 0  # su último día todavía no termina
    pasar(monkeypatch, 2)
    resultado = aplicar(almacen)
    assert (resultado.completadas, resultado.fotos_borradas) == (1, 1)
    fila = AutorizacionCuidador.objects.select_related("cuidador").get(pk=fila.pk)
    assert fila.estado == "COMPLETADA" and firma_valida(fila)
    assert not almacen.objetos


def test_una_viva_basta_para_conservar_la_foto(solicitar, almacen):
    rechazada = a.rechazar(ADMIN, solicitar(1).pk)
    otra = a.solicitar_fijo(
        PADRE, estudiante_id=6, cedula=cedula(1), nombres="Rosa", apellidos="Mena",
        correo="rosa1@example.com", foto=subida(), almacen=almacen, vinculos=Vinculos6(),
    )
    assert otra.cuidador_id == rechazada.cuidador_id
    assert aplicar(almacen).fotos_borradas == 0 and foto(otra.cuidador_id)


def test_una_fila_alterada_no_se_completa(temporal, almacen, monkeypatch):
    fila = temporal(1)
    AutorizacionCuidador.objects.filter(pk=fila.pk).update(solicitada_por_perfil_id=99)
    pasar(monkeypatch, 2)
    resultado = aplicar(almacen)
    assert (resultado.completadas, resultado.fallos) == (0, 1)
    # Sigue APROBADA, así que su foto se conserva para revisión.
    assert AutorizacionCuidador.objects.get(pk=fila.pk).estado == "APROBADA" and almacen.objetos


def test_sin_autorizaciones_espera_un_dia(almacen, monkeypatch):
    from cuidadores.services import registrar_fijo

    huerfano = registrar_fijo(
        actor(), cedula=cedula(1), nombres="Rosa", apellidos="Mena", correo="r@example.com", foto=subida(),
        almacen=almacen,
    )
    assert aplicar(almacen).fotos_borradas == 0
    Cuidador.objects.filter(pk=huerfano.pk).update(creado_en=timezone.now() - timedelta(days=2))
    assert aplicar(almacen).fotos_borradas == 1 and not almacen.objetos


def test_el_titular_no_tiene_foto_que_borrar(almacen):
    titular()
    assert aplicar(almacen).fotos_borradas == 0


def test_si_el_almacen_falla_se_reintenta_despues(solicitar, temporal, almacen, monkeypatch):
    primera, segunda = a.rechazar(ADMIN, solicitar(1).pk), a.rechazar(ADMIN, solicitar(2).pk)
    eliminar, llamadas = almacen.eliminar, []

    def falla_la_primera(key):
        llamadas.append(key)
        if len(llamadas) == 1:
            raise ConnectionError
        eliminar(key)

    monkeypatch.setattr(almacen, "eliminar", falla_la_primera)
    resultado = aplicar(almacen)
    assert (resultado.fotos_borradas, resultado.fallos) == (1, 1)
    # La clave fallida se conserva y la siguiente ejecución la borra.
    assert sum(bool(foto(f.cuidador_id)) for f in (primera, segunda)) == 1
    assert aplicar(almacen).fotos_borradas == 1 and not almacen.objetos


def test_la_solicitud_vuelve_a_subir_la_foto_borrada(solicitar, almacen):
    rechazada = a.rechazar(ADMIN, solicitar(1).pk)
    aplicar(almacen)
    nueva = solicitar(1)
    assert nueva.cuidador_id == rechazada.cuidador_id
    assert foto(nueva.cuidador_id) in almacen.objetos


def test_si_la_foto_se_borra_a_mitad_de_la_solicitud_se_rechaza(solicitar, almacen, monkeypatch):
    rechazada = a.rechazar(ADMIN, solicitar(1).pk)
    registrar = a.registrar_fijo

    def y_entonces_corre_la_retencion(*args, **kwargs):
        cuidador = registrar(*args, **kwargs)
        aplicar(almacen)
        return cuidador

    monkeypatch.setattr(a, "registrar_fijo", y_entonces_corre_la_retencion)
    with pytest.raises(a.ConflictoAutorizacion, match="foto"):
        solicitar(1)
    assert foto(rechazada.cuidador_id) == ""
    assert not AutorizacionCuidador.objects.filter(estado="PENDIENTE").exists()


def test_comando(solicitar, almacen, monkeypatch, capsys):
    call_command("aplicar_retencion")
    assert "Fotos borradas: 0" in capsys.readouterr().out
    a.rechazar(ADMIN, solicitar(1).pk)
    # Sin almacén configurado, falla y lo deja para la próxima ejecución.
    with pytest.raises(CommandError):
        call_command("aplicar_retencion")
    monkeypatch.setattr(puertos, "almacen", lambda: almacen)
    call_command("aplicar_retencion")
    assert "Fotos borradas: 1" in capsys.readouterr().out


def test_borra_las_fotos_y_correos_de_un_conflicto_y_conserva_la_huella(solicitar, almacen):
    from cuidadores.services import registrar_fijo

    primera = solicitar(1)
    otro = actor(perfil_id=20)
    datos = {"cedula": cedula(1), "nombres": "Rosa", "apellidos": "Mena", "almacen": almacen}
    registrar_fijo(otro, **datos, correo="falso@example.com", foto=subida())
    assert aplicar(almacen).fotos_borradas == 0 and len(almacen.objetos) == 2
    a.rechazar(ADMIN, primera.pk)
    assert aplicar(almacen).fotos_borradas == 1
    assert not almacen.objetos
    assert not PropuestaFijo.objects.exclude(correo_cifrado="", foto_documento_key="").exists()
    assert sorted(PropuestaFijo.objects.values_list("estado", flat=True)) == ["DESCARTADA", "VALIDA"]
    assert aplicar(almacen).fotos_borradas == 0
    # Vuelve a intentarlo con el correo falso: se detecta aunque el verdadero ya se borró.
    registrar_fijo(otro, **datos, correo="falso@example.com", foto=subida())
    assert PropuestaFijo.objects.filter(estado="CONFLICTO").count() == 1


def test_un_conflicto_sin_foto_registrada_no_se_delata(solicitar, almacen):
    """Tras la retención la foto registrada está vacía; pedir reenviarla revelaría el conflicto."""
    a.rechazar(ADMIN, solicitar(1).pk)
    aplicar(almacen)
    otra = a.solicitar_fijo(
        PADRE, estudiante_id=6, cedula=cedula(1), nombres="Rosa", apellidos="Mena",
        correo="falso@example.com", foto=subida(), almacen=almacen, vinculos=Vinculos6(),
    )
    assert otra.estado == "PENDIENTE"
    assert PropuestaFijo.objects.get(estado="CONFLICTO").foto_documento_key in almacen.objetos
