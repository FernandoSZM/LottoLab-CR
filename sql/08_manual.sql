-- Propuesta para revisión y ensayo aislado después de 06 y 07. No se ejecuta al iniciar.
BEGIN;
CREATE ROLE lottolab_manual NOLOGIN;
CREATE ROLE lottolab_manual_owner NOLOGIN;
GRANT USAGE ON SCHEMA public TO lottolab_manual, lottolab_manual_owner;
GRANT SELECT, INSERT, MAINTAIN ON public.draws TO lottolab_manual_owner;
CREATE TABLE public.manual_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    db_actor name NOT NULL DEFAULT session_user,
    actor text NOT NULL CHECK (length(actor)>2),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    evidence bytea NOT NULL CHECK (octet_length(evidence) BETWEEN 1 AND 2000000),
    digest text GENERATED ALWAYS AS (encode(sha256(evidence),'hex')) STORED
);
REVOKE ALL ON public.manual_events FROM PUBLIC;
GRANT INSERT ON public.manual_events TO lottolab_manual_owner;
GRANT SELECT(id,payload,recorded_at) ON public.manual_events TO lottolab_dashboard;
CREATE FUNCTION public.manual_record(actor text, body jsonb, proof bytea) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    item jsonb;
    last_id bigint;
    last_time timestamp;
    last_number text;
    stamp timestamp;
BEGIN
    LOCK TABLE public.draws IN SHARE ROW EXCLUSIVE MODE;
    SELECT draw_id, draw_date+draw_time, winning_number INTO STRICT last_id,last_time,last_number
    FROM public.draws ORDER BY draw_id DESC LIMIT 1;
    IF body->>'tipo' = 'importacion' AND jsonb_array_length(body->'filas') > 0 THEN
        FOR item IN SELECT value FROM jsonb_array_elements(body->'filas') LOOP
            stamp := (item->>1)::date + (item->>2)::time;
            IF (item->>0)::bigint IS DISTINCT FROM last_id+1 OR stamp IS NULL OR stamp <= last_time
               OR stamp > timezone('America/Costa_Rica',clock_timestamp())
               OR coalesce(item->>3,'') !~ '^[0-9]{2}$' OR coalesce(item->>4,'') !~ '^https://.+' THEN
                RAISE EXCEPTION 'Lote manual inválido';
            END IF;
            last_id := last_id+1;
            last_time := stamp;
            INSERT INTO public.draws(draw_id,draw_date,draw_time,winning_number,description,data_source,synced_at)
            VALUES(last_id,stamp::date,stamp::time,item->>3,'Ingreso manual','manual',clock_timestamp());
        END LOOP;
    ELSIF body->>'tipo' = 'acreditacion' THEN
        IF (body->>'sorteo')::bigint IS DISTINCT FROM last_id OR body->>'numero' IS DISTINCT FROM last_number
           OR (body->>'instante')::timestamp IS DISTINCT FROM last_time
           OR coalesce(body->>'fuente','') !~ '^https://([a-zA-Z0-9-]+[.])*jps[.]go[.]cr/'
           OR NOT coalesce((body->>'vence')::timestamptz > clock_timestamp()
                AND (body->>'vence')::timestamptz <= clock_timestamp()+interval '5 minutes'
                AND (body->>'objetivo')::timestamptz >= (body->>'vence')::timestamptz+interval '15 minutes', false)
        THEN RAISE EXCEPTION 'Constancia fuera de vigencia'; END IF;
    ELSE
        RAISE EXCEPTION 'Operación desconocida';
    END IF;
    INSERT INTO public.manual_events(actor,payload,evidence) VALUES($1,$2,$3);
END $$;
REVOKE ALL ON FUNCTION public.manual_record(text,jsonb,bytea) FROM PUBLIC;
GRANT CREATE ON SCHEMA public TO lottolab_manual_owner;
ALTER FUNCTION public.manual_record(text,jsonb,bytea) OWNER TO lottolab_manual_owner;
REVOKE CREATE ON SCHEMA public FROM lottolab_manual_owner;
GRANT EXECUTE ON FUNCTION public.manual_record(text,jsonb,bytea) TO lottolab_manual;
COMMIT;
