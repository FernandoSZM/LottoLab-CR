-- Ejecutar como propietario después de 07_prospective_predictions.sql.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
-- El sincronizador solo puede solicitar este bloqueo concreto sobre draws.
CREATE OR REPLACE FUNCTION public.prospective_sync_lock() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, pg_temp AS $$
BEGIN
    LOCK TABLE public.draws IN SHARE ROW EXCLUSIVE MODE;
END
$$;
REVOKE EXECUTE ON FUNCTION public.prospective_sync_lock() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.prospective_sync_lock() TO lottolab_sync;
GRANT SELECT ON public.prospective_history, public.prospective_schedule TO lottolab_dashboard;
GRANT SELECT, INSERT ON public.prospective_calendar TO lottolab_calendar;
GRANT SELECT ON public.prospective_experiments,public.prospective_calendar,
    public.prospective_batches,public.prospective_predictions,public.prospective_confirmations,
    public.prospective_evaluations,public.prospective_history
    TO lottolab_generator,lottolab_verifier,lottolab_evaluator;
GRANT INSERT ON public.prospective_batches, public.prospective_predictions TO lottolab_generator;
GRANT INSERT ON public.prospective_confirmations TO lottolab_verifier;
GRANT INSERT ON public.prospective_evaluations TO lottolab_evaluator;
GRANT EXECUTE ON FUNCTION public.prospective_lock_context() TO lottolab_generator,lottolab_verifier,lottolab_evaluator;
GRANT EXECUTE ON FUNCTION public.prospective_next(),public.prospective_check_conflict(text,bigint),
    public.prospective_valid_probabilities(double precision[]) TO lottolab_generator;
GRANT EXECUTE ON FUNCTION public.prospective_rank(double precision[])
    TO lottolab_generator,lottolab_verifier,lottolab_evaluator,lottolab_dashboard;
COMMIT;
