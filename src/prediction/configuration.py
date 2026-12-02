from dataclasses import dataclass


@dataclass(frozen=True)
class ParametrosPredictivos:
    intensidad_markov: int
    c_logistica: float


PARAMETROS_PREDICTOR = ParametrosPredictivos(300, 0.00001)
PARAMETROS_WALK_FORWARD_ORIGINAL = ParametrosPredictivos(100, 0.01)
PERFILES_BACKTESTING = {
    "predictor": PARAMETROS_PREDICTOR,
    "historico": PARAMETROS_WALK_FORWARD_ORIGINAL,
}
