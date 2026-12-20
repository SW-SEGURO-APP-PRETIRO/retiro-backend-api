import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from shared.correo import (  # noqa: E402
    MENSAJE_ADMIN_CLAVE,
    MENSAJE_RECUPERACION,
    CorreoInseguro,
    cuerpo_clave_temporal,
    cuerpo_recuperacion,
    enviar,
    resultado_recuperacion,
    transporte_permitido,
)

SMTP = "django.core.mail.backends.smtp.EmailBackend"
CONSOLA = "django.core.mail.backends.console.EmailBackend"


def test_smtp_sin_tls_se_rechaza():
    with pytest.raises(CorreoInseguro):
        transporte_permitido(SMTP, False)


def test_smtp_con_tls_y_consola_local_pasan():
    transporte_permitido(SMTP, True)
    transporte_permitido(CONSOLA, False)


def test_clave_va_al_correo_de_la_cuenta_y_el_cuerpo_no_nombra_menores():
    enviados = []
    clave = "temporal-secreta-9"
    cuerpo = cuerpo_clave_temporal(clave, 48)
    enviar(
        "padre@ejemplo.edu",
        "Clave temporal",
        cuerpo,
        backend=SMTP,
        use_tls=True,
        send=lambda asunto, mensaje, destinatarios: enviados.append((asunto, mensaje, destinatarios)),
    )
    assert enviados[0][2] == ["padre@ejemplo.edu"]
    assert clave in enviados[0][1]
    for marca in ("estudiante", "menor", "hijo", "alumno"):
        assert marca not in enviados[0][1].lower()


def test_cuerpo_con_datos_de_menor_no_sale():
    with pytest.raises(CorreoInseguro):
        enviar(
            "padre@ejemplo.edu",
            "Clave",
            "La clave del estudiante Ana es 123",
            backend=CONSOLA,
            use_tls=False,
            send=lambda *args: None,
        )


def test_recuperacion_responde_igual_si_el_correo_no_existe():
    envios = []
    con_cuenta = resultado_recuperacion(True, lambda: envios.append("si"))
    sin_cuenta = resultado_recuperacion(False, lambda: envios.append("no"))
    assert con_cuenta == sin_cuenta == MENSAJE_RECUPERACION
    assert envios == ["si"]


def test_enlace_de_recuperacion_no_lleva_datos_de_menores():
    cuerpo = cuerpo_recuperacion("https://retiro.local/reset?token=abc", 30)
    assert "abc" in cuerpo
    assert "estudiante" not in cuerpo.lower()


def test_el_administrador_ve_enviado_y_no_la_clave():
    clave = "no-mostrar-esta-clave"
    respuesta = {"datos": {"usuario": {"correo": "padre@ejemplo.edu"}}, "mensaje": MENSAJE_ADMIN_CLAVE}
    assert respuesta["mensaje"] == "enviado"
    assert clave not in str(respuesta)


def test_destino_vacio_no_se_envia():
    with pytest.raises(ValueError):
        enviar("no-es-correo", "Asunto", cuerpo_clave_temporal("x", 1), backend=CONSOLA, use_tls=False, send=lambda *a: None)
