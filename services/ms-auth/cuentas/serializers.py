import re

from rest_framework import serializers

from cuentas.models import Usuario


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


class PostulanteSerializer(Estricto):
    institucion_id = serializers.IntegerField(min_value=1)
    correo = serializers.EmailField(max_length=254)
    cedula = serializers.CharField(max_length=10)
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    # `ms-instituciones` acepta 20 caracteres con separadores; `ms-identidades` guarda 15.
    telefono = serializers.CharField(max_length=20, allow_blank=True)
    password_hash = Texto(max_length=255)
    contrasena_temporal = serializers.BooleanField()

    def validate_telefono(self, valor):
        limpio = re.sub(r"[\s().-]", "", valor)
        if len(limpio) > 15:
            raise serializers.ValidationError("El teléfono tiene demasiados dígitos.")
        return limpio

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
    """Pedir `rol` o `institucion_id` da 400: ignorarlos mostraría cuentas que no son del filtro."""

    estado = serializers.ChoiceField(Usuario.Estado.choices, required=False)
    pagina = serializers.IntegerField(min_value=1, required=False)
