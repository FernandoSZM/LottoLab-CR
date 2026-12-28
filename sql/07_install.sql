\set ON_ERROR_STOP on
-- Instalación inicial. No adoptar objetos existentes con una estructura o propietario desconocidos.
DO $$
BEGIN
    IF current_setting('server_version_num')::int < 170000
       OR (SELECT count(*) FROM pg_attribute WHERE attrelid='public.draws'::regclass
           AND attname IN ('draw_id','draw_date','draw_time','winning_number','mega_number',
               'is_reventado','ball_color','prize_multiplier','draw_status','valid_until','data_source','synced_at')
           AND NOT attisdropped) <> 12 THEN
        RAISE EXCEPTION 'Se requieren PostgreSQL 17 o posterior y la migración 06.';
    END IF;
    IF EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace AND relname LIKE 'prospective\_%')
       OR EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace AND proname LIKE 'prospective\_%') THEN
        RAISE EXCEPTION 'Ya existen objetos prospectivos. Revise la instalación antes de continuar.';
    END IF;
END
$$;
\ir 07_roles.sql
SET ROLE lottolab_owner;
\ir 07_prospective_predictions.sql
\ir 07_grants.sql
RESET ROLE;
