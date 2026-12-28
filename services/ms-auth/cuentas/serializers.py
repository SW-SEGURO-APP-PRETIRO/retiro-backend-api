import re

from rest_framework import serializers

from cuentas.identidades import MAX_ID
from cuentas.models import Usuario
from shared.jwt_plazos import ROLES_CERRADOS
from shared.validadores import validar_cedula_ec


class Estricto(serializers.Serializer):
    """Rechaza campos desconocidos: el contrato usa `additionalProperties: false`."""

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError({"detalle": ["Campos no permitidos."]})
        return super().to_internal_value(data)


class Texto(serializers.CharField):
    """Solo cadenas, sin recortar espacios: forman parte de la clave."""

    def __init__(self, **opciones):
        super().__init__(**{"trim_whitespace": False, "max_length": 512, **opciones})

    def to_internal_value(self, data):
        if not isinstance(data, str):
            raise serializers.ValidationError("Debe ser texto.")
        return super().to_internal_value(data)


class CodigoTotp(serializers.RegexField):
    def __init__(self, **opciones):
        super().__init__(r"\A[0-9]{6}\Z", **opciones)


class IngresoSerializer(Estricto):
    correo = serializers.EmailField(max_length=254)
    contrasena = Texto()
    codigo_totp = CodigoTotp(required=False)


class RefreshSerializer(Estricto):
    refresh = Texto(max_length=4096)


class ReautenticacionSerializer(Estricto):
    contrasena = Texto()
    codigo_totp = CodigoTotp()


class CambioTemporalSerializer(Estricto):
    ticket = Texto()
    contrasena_actual = Texto()
    # La longitud la comprueba la política, que responde POLITICA_CONTRASENA.
    nueva_contrasena = Texto()


class TicketSerializer(Estricto):
    ticket = Texto()


class ConfirmacionEnrolamientoSerializer(Estricto):
    ticket = Texto()
    codigo_totp = CodigoTotp()


class SolicitudRecuperacionSerializer(Estricto):
    correo = serializers.EmailField(max_length=254)


class ConfirmacionRecuperacionSerializer(Estricto):
    token = Texto()
    nueva_contrasena = Texto()


class _DatosPersona(Estricto):
    correo = serializers.EmailField(max_length=254)
    cedula = serializers.CharField(max_length=10)
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    # `ms-instituciones` acepta 20 caracteres con separadores; `ms-identidades` guarda 15.
    telefono = serializers.CharField(max_length=20, allow_blank=True)

    def validate_telefono(self, valor):
        limpio = re.sub(r"[\s().-]", "", valor)
        if len(limpio) > 15:
            raise serializers.ValidationError("El teléfono tiene demasiados dígitos.")
        return limpio


class PostulanteSerializer(_DatosPersona):
    institucion_id = serializers.IntegerField(min_value=1)
    password_hash = Texto(max_length=255)
    contrasena_temporal = serializers.BooleanField()

    def validate_contrasena_temporal(self, valor):
        if valor:
            raise serializers.ValidationError("El postulante ya eligió su clave.")
        return valor


class AccionPostulanteSerializer(Estricto):
    institucion_id = serializers.IntegerField(min_value=1)
    usuario_id = serializers.IntegerField(min_value=1, allow_null=True)
    # `ms-instituciones` lo envía al compensar. Se ignora: ver `altas.compensar_postulante`.
    correo = serializers.EmailField(allow_null=True, required=False)


class CuentaSerializer(Estricto):
    correo = serializers.EmailField(max_length=254)


class VacioSerializer(Estricto):
    pass


class FiltroCuentasSerializer(Estricto):
    """Un filtro vacío (`?rol=`) da 400: DRF lo trata como ausente y saldrían todas las cuentas."""

    estado = serializers.ChoiceField(Usuario.Estado.choices, required=False)
    rol = serializers.ChoiceField(sorted(ROLES_CERRADOS), required=False)
    institucion_id = serializers.IntegerField(min_value=1, max_value=MAX_ID, required=False)
    pagina = serializers.IntegerField(min_value=1, required=False)

    def to_internal_value(self, data):
        if any(not valor.strip() for valor in data.values()):
            raise serializers.ValidationError({"detalle": ["Un filtro no puede ir vacío."]})
        return super().to_internal_value(data)


class PersonaNuevaSerializer(_DatosPersona):
    # La misma regla de `ms-identidades`: así el error es un 400 y no crea ninguna cuenta.
    cedula = serializers.CharField(max_length=10, validators=[validar_cedula_ec])


class SustitucionSerializer(Estricto):
    """El nuevo administrador va de una sola forma: una cuenta que ya existe o los datos de la persona."""

    institucion_id = serializers.IntegerField(min_value=1, max_value=MAX_ID)
    nuevo_usuario_id = serializers.IntegerField(min_value=1, max_value=MAX_ID, required=False)
    persona = PersonaNuevaSerializer(required=False)

    def validate(self, datos):
        if ("nuevo_usuario_id" in datos) == ("persona" in datos):
            raise serializers.ValidationError("Envíe `nuevo_usuario_id` o `persona`, no los dos.")
        return datos
