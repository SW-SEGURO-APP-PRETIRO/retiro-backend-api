"""Plazos y roles de contracts/jwt.md.

Sin Django ni Redis: el test del contrato lo importa y lo compara con
`x-retiro-duraciones`. Quien firma o valida un access usa estos mismos números.
"""

ROLES_CERRADOS = frozenset({
    "ADMIN_SISTEMA",
    "ADMIN_ESCOLAR",
    "PADRE",
    "GUARDIA",
    "CUIDADOR_FIJO",
})
VIDA_ACCESS_SEGUNDOS = 900
VIDA_STEP_UP_SEGUNDOS = 300
ESPERA_WSS_SEGUNDOS = 5
