-- Aprovisionamiento inicial por el administrador, una vez por clúster dedicado.
-- Fallar ante roles preexistentes evita adoptar permisos o miembros desconocidos.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
CREATE ROLE lottolab_owner NOLOGIN;
CREATE ROLE lottolab_sync NOLOGIN;
CREATE ROLE lottolab_calendar NOLOGIN;
CREATE ROLE lottolab_generator NOLOGIN;
CREATE ROLE lottolab_verifier NOLOGIN;
CREATE ROLE lottolab_evaluator NOLOGIN;
CREATE ROLE lottolab_dashboard NOLOGIN;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO lottolab_owner;
GRANT USAGE ON SCHEMA public TO lottolab_sync,lottolab_calendar,lottolab_generator,
    lottolab_verifier,lottolab_evaluator,lottolab_dashboard;
GRANT SELECT, REFERENCES, MAINTAIN ON public.draws TO lottolab_owner;
GRANT SELECT ON public.draws TO lottolab_dashboard,lottolab_sync,lottolab_calendar,
    lottolab_generator,lottolab_verifier,lottolab_evaluator;
GRANT INSERT ON public.draws TO lottolab_sync;
GRANT UPDATE (mega_number,is_reventado,ball_color,prize_multiplier,draw_status,valid_until,data_source,synced_at)
    ON public.draws TO lottolab_sync;
COMMIT;
