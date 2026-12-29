"""Caso de uso: postulación pública de una nueva institución educativa."""
from datetime import time

from django.db import IntegrityError, transaction
from django.views.decorators.debug import sensitive_variables

from instituciones.eventos import sincronizar_estado_institucion_redis
from instituciones.models import Institucion
from instituciones.services.excepciones import (
    MENSAJE_CONFLICTO_POSTULACION,
    ConflictoInstitucionError,
    ProvisionadorCuentaError,
)
from instituciones.services.provisionador import (
    ProvisionadorCuentaPort,
    _compensar_postulante_seguro,
    derivar_hash_argon2id,
    get_provisionador_cuenta,
)
from shared.event_bus import publicar_evento_auditoria


@sensitive_variables("datos", "admin_escolar", "contrasena")
def registrar_institucion(
    datos: dict,
    *,
    actor_id: int | None = None,
    ip_origen: str | None = None,
    provisionador: ProvisionadorCuentaPort | None = None,
) -> Institucion:
    """Registra una institución PENDIENTE exigiendo guardar el hash Argon2id de la credencial."""
    admin_escolar = datos["admin_escolar"]
    contrasena = admin_escolar["contrasena"]
    password_hash = derivar_hash_argon2id(contrasena)
    datos_admin_seguros = {
        "correo": admin_escolar["correo"].strip().lower(),
        "cedula": admin_escolar["cedula"].strip(),
        "nombres": admin_escolar["nombres"].strip(),
        "apellidos": admin_escolar["apellidos"].strip(),
        "telefono": (admin_escolar.get("telefono") or "").strip(),
        "password_hash": password_hash,
        "contrasena_temporal": False,
    }
    prov = provisionador or get_provisionador_cuenta()
    institucion_id_local: int | None = None
    creador_id: int | None = None
    registro_remoto_iniciado = False

    try:
        with transaction.atomic():
            institucion = Institucion.objects.create(
                nombre=datos["nombre"].strip(),
                ruc=datos["ruc"].strip(),
                direccion=datos["direccion"].strip(),
                telefono=datos["telefono"].strip(),
                correo=datos["correo"].strip().lower(),
                responsable=datos["responsable"].strip(),
                estado=Institucion.Estado.PENDIENTE,
                zona_horaria="America/Guayaquil",
                retencion_foto_entrega_dias=90,
                holgura_minutos=30,
                hora_apertura_qr=time(6, 0),
                duracion_anticipada_minutos=20,
                margen_previo_minutos=15,
                creada_por_id=actor_id,
            )
            institucion_id_local = institucion.pk
            registro_remoto_iniciado = True
            creador_id = prov.registrar_postulante(
                institucion=institucion,
                admin_escolar=datos_admin_seguros,
            )
            if isinstance(creador_id, bool) or not isinstance(creador_id, int) or creador_id <= 0:
                creador_id = None
                raise ProvisionadorCuentaError(
                    "El provisionador no devolvió un identificador de usuario válido al registrar la postulación."
                )
            institucion.creada_por_id = creador_id
            institucion.save(update_fields=["creada_por_id"])
    except ConflictoInstitucionError:
        raise
    except IntegrityError as exc:
        if registro_remoto_iniciado and institucion_id_local is not None:
            _compensar_postulante_seguro(
                prov,
                institucion_id=institucion_id_local,
                usuario_id=creador_id,
                correo=datos_admin_seguros["correo"],
            )
        raise ConflictoInstitucionError(MENSAJE_CONFLICTO_POSTULACION) from exc
    except Exception:
        if registro_remoto_iniciado and institucion_id_local is not None:
            _compensar_postulante_seguro(
                prov,
                institucion_id=institucion_id_local,
                usuario_id=creador_id,
                correo=datos_admin_seguros["correo"],
            )
        raise

    sincronizar_estado_institucion_redis(institucion.pk, institucion.estado, obligatorio=False)
    publicar_evento_auditoria(
        institucion_id=institucion.pk,
        categoria="TECNICA",
        tipo="institucion.estado",
        actor_id=institucion.creada_por_id,
        ip_origen=ip_origen,
        resultado="EXITO",
        detalle={
            "institucion_id": institucion.pk,
            "estado": institucion.estado,
            "accion": "POSTULADA",
            "ruc": institucion.ruc,
        },
        obligatorio=False,
    )
    return institucion
