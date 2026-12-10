-- Schema only: no database records, roles, credentials or grants.

CREATE TABLE public.inspections (
    batch_id uuid NOT NULL,
    station_id text NOT NULL,
    "timestamp" timestamp with time zone,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    expected_count integer NOT NULL,
    detected_count integer,
    decision text NOT NULL,
    mode text,
    route text,
    server_id text,
    mean_confidence double precision,
    cpu_percent double precision,
    ram_percent double precision,
    temperature_c double precision,
    total_ms double precision,
    end_to_end_ms double precision,
    budget_met boolean,
    raw_result jsonb NOT NULL,
    CONSTRAINT inspections_decision_check CHECK ((decision = ANY (ARRAY['PASS'::text, 'FAIL'::text, 'REVIEW'::text, 'ERROR'::text]))),
    CONSTRAINT inspections_detected_count_check CHECK ((detected_count >= 0)),
    CONSTRAINT inspections_expected_count_check CHECK (((expected_count >= 1) AND (expected_count <= 100)))
);

CREATE TABLE public.stations (
    station_id text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

ALTER TABLE ONLY public.inspections
    ADD CONSTRAINT inspections_pkey PRIMARY KEY (batch_id);

ALTER TABLE ONLY public.stations
    ADD CONSTRAINT stations_pkey PRIMARY KEY (station_id);

CREATE INDEX idx_inspections_received ON public.inspections USING btree (received_at DESC);

CREATE INDEX idx_inspections_station_time ON public.inspections USING btree (station_id, received_at DESC);

ALTER TABLE ONLY public.inspections
    ADD CONSTRAINT inspections_station_id_fkey FOREIGN KEY (station_id) REFERENCES public.stations(station_id);
