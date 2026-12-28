-- Opcional si el administrador ya dispone de identidades individuales equivalentes.
-- Configure la autenticación fuera del repositorio. No se asignan contraseñas aquí.
BEGIN;
CREATE ROLE piloto_sync LOGIN IN ROLE lottolab_sync;
CREATE ROLE piloto_calendar LOGIN IN ROLE lottolab_calendar;
CREATE ROLE piloto_generator LOGIN IN ROLE lottolab_generator;
CREATE ROLE piloto_verifier LOGIN IN ROLE lottolab_verifier;
CREATE ROLE piloto_evaluator LOGIN IN ROLE lottolab_evaluator;
CREATE ROLE piloto_dashboard LOGIN IN ROLE lottolab_dashboard;
COMMIT;
