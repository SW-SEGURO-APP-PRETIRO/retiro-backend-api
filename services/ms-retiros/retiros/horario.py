"""Reglas de tiempo de los pases. Todo se calcula en la zona del plantel; se compara en UTC."""
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

APERTURA = time(6, 0)
ROTACION = timedelta(seconds=30)
ANTICIPADA = timedelta(minutes=20)


@dataclass(frozen=True)
class Horario:
    zona: ZoneInfo
    hora_salida: time
    holgura: timedelta

    def dia(self, ahora: datetime) -> date:
        """Día local del plantel. En UTC ya puede ser el siguiente."""
        return ahora.astimezone(self.zona).date()

    def apertura(self, dia: date) -> datetime:
        return self._instante(dia, APERTURA)

    def salida(self, dia: date) -> datetime:
        return self._instante(dia, self.hora_salida)

    def vence(self, dia: date) -> datetime:
        return self.salida(dia) + self.holgura

    def _instante(self, dia: date, hora: time) -> datetime:
        # Se pasa a UTC antes de sumar: así la holgura son minutos reales aunque cambie la hora.
        return datetime.combine(dia, hora, tzinfo=self.zona).astimezone(UTC)
