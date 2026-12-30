"""Excepciones de dominio para ms-instituciones."""

# Mensaje genérico para el formulario público de postulación (evita enumerar RUC, correo o cédula).
MENSAJE_CONFLICTO_POSTULACION = "No se pudo registrar la postulación con esos datos."


class EstadoInstitucionInvalidoError(ValueError):
    """Se lanza cuando una transición de estado de institución no es válida."""


class ConflictoInstitucionError(ValueError):
    """Se lanza ante colisiones de unicidad dentro de la institución."""


class ProvisionadorCuentaError(RuntimeError):
    """Se lanza cuando no se puede guardar, activar, desactivar o compensar la cuenta del administrador escolar."""
