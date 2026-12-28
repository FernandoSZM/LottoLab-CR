BEGIN;

SET LOCAL search_path TO pg_catalog, public, pg_temp;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$
BEGIN
    IF current_setting('server_version_num')::int < 170000 THEN
        RAISE EXCEPTION 'El piloto requiere PostgreSQL 17 o posterior para transaction_timeout.';
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS public.prospective_experiments (
    experiment_id text PRIMARY KEY,
    margin_minutes integer NOT NULL DEFAULT 15 CHECK (margin_minutes = 15),
    first_draw_id bigint NOT NULL CHECK (first_draw_id > 0),
    definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object' AND definition <> '{}'::jsonb)
);

INSERT INTO public.prospective_experiments (experiment_id, first_draw_id, definition)
VALUES ('nuevos-tiempos-rapidas-v1', 16907, '{
    "uniforme": {"version":"1","configuracion":{}},
    "bayesiano": {"version":"1","configuracion":{"alpha":1}},
    "movil-100": {"version":"1","configuracion":{"ventana":100,"alpha":1}},
    "movil-250": {"version":"1","configuracion":{"ventana":250,"alpha":1}},
    "movil-500": {"version":"1","configuracion":{"ventana":500,"alpha":1}},
    "movil-1000": {"version":"1","configuracion":{"ventana":1000,"alpha":1}},
    "exponencial": {"version":"1","configuracion":{"semivida":250,"alpha":1}},
    "markov": {"version":"1","configuracion":{"intensidad":300,"previa":"uniforme"}}
}') ON CONFLICT (experiment_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.prospective_calendar (
    calendar_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    target_at timestamptz NOT NULL CHECK (isfinite(target_at)),
    predecessor_draw_id bigint NOT NULL REFERENCES public.draws(draw_id)
        CHECK (predecessor_draw_id BETWEEN 1 AND 9223372036854775806),
    expected_draw_id bigint NOT NULL,
    status text NOT NULL CHECK (status = 'programado'),
    verified_at timestamptz NOT NULL CHECK (isfinite(verified_at)),
    valid_until timestamptz NOT NULL CHECK (isfinite(valid_until)),
    recorded_at timestamptz NOT NULL,
    source_url text NOT NULL CHECK (source_url ~ '^https://([a-zA-Z0-9-]+\.)*jps\.go\.cr(/[^[:space:]]*)?$'),
    evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    cover_sha256 text NOT NULL CHECK (cover_sha256 ~ '^[0-9a-f]{64}$'),
    special_time boolean NOT NULL,
    CHECK (source_url = 'https://jps.go.cr/resultados/nuevos-tiempos-reventados'),
    CHECK (expected_draw_id - 1 = predecessor_draw_id),
    CHECK (verified_at <= recorded_at AND recorded_at < valid_until
           AND valid_until <= verified_at + interval '5 minutes'),
    CHECK (recorded_at < target_at - interval '15 minutes'),
    CONSTRAINT prospective_calendar_revision UNIQUE NULLS NOT DISTINCT
        (target_at, predecessor_draw_id, expected_draw_id, status, verified_at, valid_until, source_url, evidence_sha256, cover_sha256)
);

CREATE INDEX IF NOT EXISTS prospective_calendar_by_predecessor
    ON public.prospective_calendar (predecessor_draw_id, verified_at DESC, calendar_id DESC);
CREATE INDEX IF NOT EXISTS prospective_calendar_by_target
    ON public.prospective_calendar (predecessor_draw_id, target_at, verified_at DESC, calendar_id DESC);

CREATE OR REPLACE FUNCTION public.prospective_record_calendar() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
BEGIN
    NEW.recorded_at := clock_timestamp();
    RETURN NEW;
END
$$;

CREATE OR REPLACE TRIGGER prospective_record_calendar BEFORE INSERT ON public.prospective_calendar
    FOR EACH ROW EXECUTE FUNCTION public.prospective_record_calendar();

CREATE TABLE IF NOT EXISTS public.prospective_batches (
    batch_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    experiment_id text NOT NULL REFERENCES public.prospective_experiments,
    calendar_id bigint NOT NULL REFERENCES public.prospective_calendar,
    generated_at timestamptz NOT NULL,
    generator_pid integer NOT NULL,
    generation_xid xid8 NOT NULL,
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object' AND manifest <> '{}'::jsonb),
    checked_at timestamptz NOT NULL,
    checked_until timestamptz NOT NULL,
    check_sha256 text NOT NULL CHECK (check_sha256 ~ '^[0-9a-f]{64}$'),
    check_cover_sha256 text NOT NULL CHECK (check_cover_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (checked_at <= generated_at AND generated_at < checked_until
           AND checked_until <= checked_at + interval '5 minutes'),
    target_at timestamptz NOT NULL,
    last_draw_id bigint NOT NULL REFERENCES public.draws(draw_id),
    history_count integer NOT NULL CHECK (history_count >= 1000),
    history_sha256 text NOT NULL CHECK (history_sha256 ~ '^[0-9a-f]{64}$'),
    code_sha256 text NOT NULL CHECK (code_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK (generated_at < target_at - interval '15 minutes'),
    UNIQUE (experiment_id, target_at)
);
CREATE INDEX IF NOT EXISTS prospective_batches_by_predecessor ON public.prospective_batches (experiment_id, last_draw_id);

-- Las escrituras prospectivas se serializan y se coordinan con el cargador y la sincronización.
CREATE OR REPLACE FUNCTION public.prospective_lock_context() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, public, pg_temp AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Las escrituras prospectivas requieren READ COMMITTED.' USING ERRCODE = '23514';
    END IF;
    PERFORM pg_advisory_xact_lock(724692, 7);
    LOCK TABLE public.draws, public.prospective_calendar IN SHARE MODE;
END
$$;
REVOKE EXECUTE ON FUNCTION public.prospective_lock_context() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.prospective_next() RETURNS public.prospective_calendar
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    previous public.draws%ROWTYPE;
    appointment public.prospective_calendar%ROWTYPE;
    now_at timestamptz := clock_timestamp();
    previous_at timestamp;
BEGIN
    SELECT * INTO previous FROM public.draws ORDER BY draw_id DESC LIMIT 1;
    IF NOT FOUND OR previous.data_source IS NULL
        OR previous.data_source NOT IN ('jps_api', 'jps_api_enrichment')
        OR previous.synced_at IS NULL OR previous.synced_at > now_at THEN
        RAISE EXCEPTION 'El último sorteo carece de un resultado oficial sincronizado.' USING ERRCODE = '23514';
    END IF;
    previous_at := previous.draw_date + previous.draw_time;
    IF previous_at AT TIME ZONE 'America/Costa_Rica' > previous.synced_at
        OR EXISTS (SELECT 1 FROM public.draws WHERE draw_id <> previous.draw_id AND draw_date + draw_time >= previous_at) THEN
        RAISE EXCEPTION 'La cronología del último sorteo es ambigua.' USING ERRCODE = '23514';
    END IF;

    SELECT * INTO appointment FROM public.prospective_calendar
    WHERE predecessor_draw_id = previous.draw_id
    ORDER BY verified_at DESC, calendar_id DESC LIMIT 1;

    IF NOT FOUND OR appointment.status <> 'programado'
        OR appointment.verified_at < (previous_at AT TIME ZONE 'America/Costa_Rica')
        OR appointment.verified_at > now_at OR now_at >= appointment.valid_until OR now_at >= appointment.target_at - interval '15 minutes' THEN
        RAISE EXCEPTION 'Falta una constancia oficial vigente del próximo sorteo después de %.', previous.draw_id
            USING ERRCODE = '23514';
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.draws
        WHERE draw_id = appointment.expected_draw_id
           OR draw_date + draw_time = appointment.target_at AT TIME ZONE 'America/Costa_Rica'
    ) THEN
        RAISE EXCEPTION 'Ya existe un resultado para el objetivo.' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT FROM public.prospective_batches b JOIN LATERAL (
            SELECT status FROM public.prospective_evaluations WHERE batch_id=b.batch_id ORDER BY evaluation_id DESC LIMIT 1
        ) e ON true
        WHERE b.last_draw_id=previous.draw_id AND b.target_at=appointment.target_at AND e.status='cancelado'
    ) THEN
        RAISE EXCEPTION 'El horario ya se canceló. Revise la programación oficial.' USING ERRCODE='23514';
    END IF;
    RETURN appointment;
END
$$;

CREATE OR REPLACE FUNCTION public.prospective_check_conflict(experiment_key text, appointment_id bigint) RETURNS void
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    appointment public.prospective_calendar%ROWTYPE;
BEGIN
    SELECT * INTO STRICT appointment FROM public.prospective_calendar WHERE calendar_id = appointment_id;
    IF EXISTS (
        SELECT 1 FROM public.prospective_batches prior_batch
        WHERE prior_batch.experiment_id = experiment_key
          AND prior_batch.last_draw_id = appointment.predecessor_draw_id
          AND prior_batch.target_at <> appointment.target_at
          AND 'cancelado' IS DISTINCT FROM (
              SELECT e.status FROM public.prospective_evaluations e
              WHERE e.batch_id = prior_batch.batch_id
              ORDER BY e.evaluation_id DESC LIMIT 1
          )
    ) THEN
        RAISE EXCEPTION 'Ya existe un lote para este predecesor. Cualquier cambio requiere una cancelación certificada.'
            USING ERRCODE = '23514';
    END IF;
END
$$;

CREATE OR REPLACE FUNCTION public.prospective_guard_batch() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    appointment public.prospective_calendar%ROWTYPE;
    first_draw bigint;
    observed_rows bigint;
    clean_rows bigint;
    clean_suffix bigint;
    valid_order boolean;
BEGIN
    PERFORM public.prospective_lock_context();
    appointment := public.prospective_next();
    IF NEW.calendar_id <> appointment.calendar_id THEN
        RAISE EXCEPTION 'La constancia del objetivo cambió o el resultado ya está disponible.' USING ERRCODE = '23514';
    END IF;
    PERFORM public.prospective_check_conflict(NEW.experiment_id, appointment.calendar_id);
    SELECT first_draw_id INTO STRICT first_draw FROM public.prospective_experiments
    WHERE experiment_id = NEW.experiment_id;

    WITH ordered AS (
        SELECT draw_id, winning_number, draw_time, draw_date + draw_time AS played_at,
               lag(draw_date + draw_time) OVER (ORDER BY draw_id) AS previous_at,
               count(*) OVER (PARTITION BY draw_date, draw_time) AS same_time
        FROM public.draws WHERE draw_id BETWEEN first_draw AND appointment.predecessor_draw_id
    )
    SELECT count(*), count(*) FILTER (WHERE same_time = 1),
           count(*) FILTER (WHERE same_time = 1 AND draw_id > appointment.predecessor_draw_id - 1000),
           bool_and((previous_at IS NULL OR previous_at <= played_at) AND draw_time < time '24:00'
                    AND (winning_number ~ '^[0-9]{2}$') IS TRUE)
    INTO observed_rows, clean_rows, clean_suffix, valid_order
    FROM ordered;
    IF observed_rows <> appointment.predecessor_draw_id - first_draw + 1 OR clean_suffix <> 1000
        OR NEW.history_count <> clean_rows OR valid_order IS NOT TRUE THEN
        RAISE EXCEPTION 'El lote no corresponde a un historial completo y consecutivo del experimento.'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.checked_at < appointment.verified_at THEN
        RAISE EXCEPTION 'La revalidación precede al calendario.' USING ERRCODE = '23514';
    END IF;
    NEW.generator_pid := pg_backend_pid();
    NEW.generation_xid := pg_current_xact_id();
    NEW.generated_at := clock_timestamp();
    NEW.target_at := appointment.target_at;
    NEW.last_draw_id := appointment.predecessor_draw_id;
    IF NEW.generated_at >= LEAST(appointment.target_at - interval '15 minutes', appointment.valid_until, NEW.checked_until) THEN
        RAISE EXCEPTION 'El objetivo o la constancia venció durante la generación.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE TRIGGER prospective_guard_batch BEFORE INSERT ON public.prospective_batches
    FOR EACH ROW EXECUTE FUNCTION public.prospective_guard_batch();

CREATE OR REPLACE FUNCTION public.prospective_valid_probabilities(probabilities double precision[]) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT SET search_path TO pg_catalog, public, pg_temp AS $$
    SELECT COALESCE(
        array_ndims(probabilities) = 1 AND array_lower(probabilities, 1) = 1 AND cardinality(probabilities) = 100
        AND bool_and(p IS NOT NULL AND p > 0 AND p <= 1)
        AND abs(sum(p) - 1.0) <= 1e-8, false
    )
    FROM unnest(probabilities) AS entries(p)
$$;

CREATE OR REPLACE FUNCTION public.prospective_rank(probabilities double precision[]) RETURNS smallint[]
LANGUAGE sql IMMUTABLE STRICT SET search_path TO pg_catalog, public, pg_temp AS $$
    SELECT array_agg((i - 1)::smallint ORDER BY probability DESC, i)
    FROM unnest(probabilities) WITH ORDINALITY AS entries(probability, i)
$$;

CREATE TABLE IF NOT EXISTS public.prospective_predictions (
    prediction_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL REFERENCES public.prospective_batches,
    strategy text NOT NULL,
    model_version text NOT NULL,
    configuration jsonb NOT NULL,
    training_count integer NOT NULL CHECK (training_count >= 0),
    probabilities double precision[] NOT NULL CHECK (public.prospective_valid_probabilities(probabilities)),
    top_10 smallint[] GENERATED ALWAYS AS ((public.prospective_rank(probabilities))[1:10]) STORED,
    tie_rule text NOT NULL DEFAULT 'probabilidad_desc_numero_asc'
        CHECK (tie_rule = 'probabilidad_desc_numero_asc'),
    UNIQUE (batch_id, strategy)
);

CREATE OR REPLACE FUNCTION public.prospective_guard_prediction() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    model jsonb;
    batch public.prospective_batches%ROWTYPE;
BEGIN
    SELECT * INTO STRICT batch FROM public.prospective_batches WHERE batch_id = NEW.batch_id;
    SELECT definition -> NEW.strategy INTO model FROM public.prospective_experiments
    WHERE experiment_id = batch.experiment_id;
    IF model IS DISTINCT FROM jsonb_build_object('version', NEW.model_version, 'configuracion', NEW.configuration)
        OR NEW.training_count > batch.history_count THEN
        RAISE EXCEPTION 'La predicción difiere del protocolo del experimento.' USING ERRCODE = '23514';
    END IF;
    IF clock_timestamp() >= batch.target_at - interval '15 minutes' THEN
        RAISE EXCEPTION 'El horario objetivo ya pasó.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE TRIGGER prospective_guard_prediction BEFORE INSERT ON public.prospective_predictions
    FOR EACH ROW EXECUTE FUNCTION public.prospective_guard_prediction();

CREATE OR REPLACE FUNCTION public.prospective_complete_batch() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    appointment public.prospective_calendar%ROWTYPE;
BEGIN
    appointment := public.prospective_next();
    IF appointment.calendar_id <> NEW.calendar_id
       OR clock_timestamp() >= LEAST(NEW.target_at - interval '15 minutes', appointment.valid_until, NEW.checked_until) OR (
        SELECT count(*) FROM public.prospective_predictions WHERE batch_id = NEW.batch_id
    ) <> (
        SELECT count(*) FROM public.prospective_experiments e, jsonb_object_keys(e.definition)
        WHERE e.experiment_id = NEW.experiment_id
    ) THEN
        RAISE EXCEPTION 'El lote debe quedar completo y dentro del plazo en una sola transacción.'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$$;

DROP TRIGGER IF EXISTS prospective_complete_batch ON public.prospective_batches;
CREATE CONSTRAINT TRIGGER prospective_complete_batch AFTER INSERT ON public.prospective_batches
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.prospective_complete_batch();

-- La segunda sesión solo puede observar un lote ya confirmado por el generador.
CREATE TABLE IF NOT EXISTS public.prospective_confirmations (
    batch_id uuid PRIMARY KEY REFERENCES public.prospective_batches,
    observed_at timestamptz NOT NULL,
    verifier_pid integer NOT NULL,
    verifier name NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    timely boolean NOT NULL
);

CREATE OR REPLACE FUNCTION public.prospective_guard_confirmation() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    b public.prospective_batches%ROWTYPE;
    c public.prospective_calendar%ROWTYPE;
BEGIN
    PERFORM public.prospective_lock_context();
    SELECT * INTO STRICT b FROM public.prospective_batches WHERE batch_id=NEW.batch_id;
    SELECT * INTO STRICT c FROM public.prospective_calendar WHERE calendar_id=b.calendar_id;
    IF b.generator_pid=pg_backend_pid() OR b.generation_xid=pg_current_xact_id() THEN
        RAISE EXCEPTION 'Se requiere otra conexión para observar el lote.' USING ERRCODE='23514';
    END IF;
    NEW.verifier_pid := pg_backend_pid();
    NEW.verifier := session_user;
    NEW.observed_at := clock_timestamp();
    NEW.timely := NEW.observed_at >= b.generated_at
        AND NEW.observed_at < LEAST(b.target_at - interval '15 minutes', b.checked_until, c.valid_until)
        AND NOT EXISTS (SELECT FROM public.draws WHERE draw_id>b.last_draw_id)
        AND NOT EXISTS (SELECT FROM public.prospective_calendar x WHERE x.predecessor_draw_id=b.last_draw_id
            AND x.calendar_id>c.calendar_id AND x.target_at<>b.target_at);
    RETURN NEW;
END
$$;
CREATE OR REPLACE TRIGGER prospective_guard_confirmation BEFORE INSERT ON public.prospective_confirmations
    FOR EACH ROW EXECUTE FUNCTION public.prospective_guard_confirmation();

-- Cada evento afecta atómicamente a las ocho estrategias. La vista reconstruye el último estado.
CREATE TABLE IF NOT EXISTS public.prospective_evaluations (
    evaluation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES public.prospective_batches,
    previous_id bigint REFERENCES public.prospective_evaluations,
    status text NOT NULL CHECK (status IN ('evaluado','cancelado','discrepancia')),
    method text NOT NULL CHECK (method IN ('web','supervisado')),
    detail text NOT NULL CHECK (length(trim(detail)) >= 8),
    evaluated_at timestamptz NOT NULL,
    reviewer name NOT NULL,
    official_draw_id bigint NOT NULL,
    played_at timestamptz CHECK (isfinite(played_at)),
    winner text CHECK (winner ~ '^[0-9]{2}$'),
    source_url text NOT NULL CHECK (source_url ~ '^https://([a-zA-Z0-9-]+\.)*jps\.go\.cr(/[^[:space:]]*)?$'),
    evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    verified_at timestamptz NOT NULL CHECK (isfinite(verified_at)),
    valid_until timestamptz NOT NULL CHECK (isfinite(valid_until)),
    CHECK (verified_at <= evaluated_at AND evaluated_at < valid_until
           AND valid_until <= verified_at + interval '5 minutes'),
    CHECK ((status='evaluado' AND num_nonnulls(winner,played_at)=2)
        OR (status<>'evaluado' AND num_nonnulls(winner,played_at)=0)),
    UNIQUE NULLS NOT DISTINCT (batch_id, previous_id)
);
CREATE INDEX IF NOT EXISTS prospective_evaluations_latest ON public.prospective_evaluations (batch_id,evaluation_id DESC);

CREATE OR REPLACE FUNCTION public.prospective_guard_evaluation() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
DECLARE
    b public.prospective_batches%ROWTYPE;
    confirmation public.prospective_confirmations%ROWTYPE;
    prior public.prospective_evaluations%ROWTYPE;
    result public.draws%ROWTYPE;
BEGIN
    PERFORM public.prospective_lock_context();
    SELECT * INTO STRICT b FROM public.prospective_batches WHERE batch_id=NEW.batch_id;
    SELECT * INTO prior FROM public.prospective_evaluations WHERE batch_id=b.batch_id ORDER BY evaluation_id DESC LIMIT 1;
    IF NEW.previous_id IS DISTINCT FROM prior.evaluation_id THEN
        RAISE EXCEPTION 'La revisión anterior cambió. Revise el historial.' USING ERRCODE='23514';
    END IF;
    NEW.evaluated_at := clock_timestamp();
    NEW.reviewer := session_user;
    NEW.official_draw_id := b.last_draw_id+1;
    IF NEW.method='web' AND (NEW.status='cancelado' OR prior.method='supervisado'
        OR NEW.source_url <> 'https://jps.go.cr/resultados/nuevos-tiempos-reventados') THEN
        RAISE EXCEPTION 'Se requiere revisión supervisada.' USING ERRCODE='23514';
    END IF;
    IF NEW.status='evaluado' THEN
        SELECT * INTO confirmation FROM public.prospective_confirmations WHERE batch_id=b.batch_id;
        IF confirmation.timely IS NOT TRUE OR NEW.played_at > NEW.verified_at
           OR confirmation.observed_at >= NEW.played_at - interval '15 minutes' THEN
            RAISE EXCEPTION 'No se acredita la anticipación del lote.' USING ERRCODE='23514';
        END IF;
        SELECT * INTO result FROM public.draws WHERE draw_id=NEW.official_draw_id;
        IF NEW.method='web' AND (result.draw_id IS NULL OR result.data_source IS NULL
            OR result.data_source NOT IN ('jps_api','jps_api_enrichment')
            OR result.synced_at IS NULL OR result.synced_at < NEW.played_at OR result.synced_at > NEW.evaluated_at
            OR NEW.played_at <> b.target_at OR result.winning_number IS DISTINCT FROM NEW.winner
            OR (result.draw_date+result.draw_time) AT TIME ZONE 'America/Costa_Rica' <> NEW.played_at
            OR EXISTS (SELECT FROM public.draws WHERE draw_id<>result.draw_id
                AND draw_date+draw_time=NEW.played_at AT TIME ZONE 'America/Costa_Rica')) THEN
            RAISE EXCEPTION 'El resultado y la programación requieren revisión.' USING ERRCODE='23514';
        END IF;
        IF EXISTS (
            SELECT FROM public.prospective_batches x
            JOIN LATERAL (SELECT status FROM public.prospective_evaluations WHERE batch_id=x.batch_id
                          ORDER BY evaluation_id DESC LIMIT 1) e ON true
            WHERE x.experiment_id=b.experiment_id AND x.last_draw_id=b.last_draw_id
              AND x.batch_id<>b.batch_id AND e.status='evaluado'
        ) THEN
            RAISE EXCEPTION 'El sorteo ya está evaluado en otro lote del experimento.' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE OR REPLACE TRIGGER prospective_guard_evaluation BEFORE INSERT ON public.prospective_evaluations
    FOR EACH ROW EXECUTE FUNCTION public.prospective_guard_evaluation();

CREATE OR REPLACE FUNCTION public.prospective_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog, public, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'El registro prospectivo es inmutable.' USING ERRCODE = '23514';
END
$$;
DO $$
DECLARE
    relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['prospective_experiments','prospective_calendar','prospective_batches',
            'prospective_predictions','prospective_confirmations','prospective_evaluations'] LOOP
        EXECUTE format('CREATE OR REPLACE TRIGGER prospective_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.%I
                        FOR EACH STATEMENT EXECUTE FUNCTION public.prospective_immutable()', relation);
    END LOOP;
END
$$;

CREATE OR REPLACE VIEW public.prospective_history AS
WITH latest AS (
    SELECT DISTINCT ON (batch_id) * FROM public.prospective_evaluations ORDER BY batch_id,evaluation_id DESC
), current_batches AS (
    SELECT b.*, v.observed_at, v.timely, e.detail, e.evaluation_id, e.evaluated_at, e.method,
           e.official_draw_id, e.winner, e.played_at,
           CASE WHEN e.status='evaluado' AND
                (v.timely IS NOT TRUE OR count(*) FILTER (WHERE e.status='evaluado') OVER
                 (PARTITION BY b.experiment_id,b.last_draw_id)>1) THEN 'discrepancia'
                WHEN e.status IS NOT NULL THEN e.status
                WHEN v.timely THEN 'confirmado'
                WHEN v.timely=false OR clock_timestamp() >= LEAST(b.target_at-interval '15 minutes',b.checked_until,c.valid_until)
                    THEN 'sin_acreditacion'
                ELSE 'pendiente' END AS status
    FROM public.prospective_batches b JOIN public.prospective_calendar c USING (calendar_id)
    LEFT JOIN public.prospective_confirmations v USING (batch_id)
    LEFT JOIN latest e USING (batch_id)
), scores AS (
    SELECT p.prediction_id,b.batch_id,b.experiment_id,b.generated_at,b.target_at,
           b.target_at AT TIME ZONE 'America/Costa_Rica' AS target_local,
           c.expected_draw_id,b.last_draw_id,b.history_count,b.history_sha256,b.code_sha256,
           c.calendar_id,c.source_url,c.evidence_sha256,p.strategy,p.model_version,p.configuration,
           p.training_count,p.probabilities,p.top_10[1:1] AS top_1,p.top_10[1:3] AS top_3,
           p.top_10[1:5] AS top_5,p.top_10,p.tie_rule,b.status,b.detail,b.evaluated_at,b.official_draw_id,
           b.observed_at,b.timely,b.method,b.evaluation_id,b.played_at,
           CASE WHEN b.status='evaluado' THEN b.winner END AS winner,
           CASE WHEN b.status='evaluado' THEN array_position(public.prospective_rank(p.probabilities),b.winner::smallint) END AS winner_position,
           CASE WHEN b.status='evaluado' THEN -ln(p.probabilities[b.winner::int+1]) END AS log_loss,
           CASE WHEN b.status='evaluado' THEN
             (SELECT sum((prob-CASE WHEN i=b.winner::int+1 THEN 1 ELSE 0 END)^2)
              FROM unnest(p.probabilities) WITH ORDINALITY AS a(prob,i)) END AS brier
    FROM current_batches b JOIN public.prospective_calendar c USING (calendar_id)
    JOIN public.prospective_predictions p USING (batch_id)
)
SELECT *,winner_position<=1 AS hit_top_1,winner_position<=3 AS hit_top_3,
       winner_position<=5 AS hit_top_5,winner_position<=10 AS hit_top_10,'prospectiva'::text AS tipo
FROM scores;

CREATE OR REPLACE VIEW public.prospective_schedule AS
SELECT c.expected_draw_id, c.target_at, c.special_time, c.verified_at, c.valid_until,
       c.target_at AT TIME ZONE 'America/Costa_Rica' AS target_local,
       c.verified_at <= clock_timestamp() AND clock_timestamp() < LEAST(c.valid_until,c.target_at-interval '15 minutes')
       AND d.data_source IN ('jps_api','jps_api_enrichment') AND d.synced_at<=clock_timestamp()
       AND c.verified_at >= (d.draw_date+d.draw_time) AT TIME ZONE 'America/Costa_Rica'
       AND NOT EXISTS (SELECT FROM public.prospective_batches b JOIN LATERAL
            (SELECT status FROM public.prospective_evaluations WHERE batch_id=b.batch_id ORDER BY evaluation_id DESC LIMIT 1) e ON true
            WHERE b.last_draw_id=c.predecessor_draw_id AND b.target_at=c.target_at AND e.status='cancelado') AS current_slot
FROM public.prospective_calendar c JOIN public.draws d ON d.draw_id=c.predecessor_draw_id
WHERE d.draw_id=(SELECT max(draw_id) FROM public.draws)
ORDER BY c.verified_at DESC,c.calendar_id DESC LIMIT 1;

REVOKE EXECUTE ON FUNCTION public.prospective_record_calendar() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_lock_context() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_next() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_check_conflict(text, bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_guard_batch() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_valid_probabilities(double precision[]) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_rank(double precision[]) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_guard_prediction() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_complete_batch() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_guard_confirmation() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_guard_evaluation() FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION public.prospective_immutable() FROM PUBLIC;

COMMIT;
