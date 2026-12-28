-- Operational store of the KPI solution (SQL database in Fabric, or Azure SQL).
-- Safe to run again: it only creates what is missing. "GO" separates the batches.
SET XACT_ABORT ON;
GO
IF SCHEMA_ID('kpi') IS NULL EXEC('CREATE SCHEMA kpi AUTHORIZATION dbo');
GO
IF OBJECT_ID('kpi.node') IS NULL
CREATE TABLE kpi.node (
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
    parent_node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NULL,
    level char(2) NOT NULL CHECK (level IN ('L1', 'L2', 'L3', 'L4')),
    INDEX ix_node_parent (parent_node_id)
);
GO
-- Every ancestor of every node, including the node itself.
IF OBJECT_ID('kpi.node_path') IS NULL
CREATE TABLE kpi.node_path (
    ancestor_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    PRIMARY KEY (ancestor_id, node_id)
);
GO
-- "expected" is the forecast made before the actual was known; "forecast" is the latest one.
IF OBJECT_ID('kpi.series_point') IS NULL
CREATE TABLE kpi.series_point (
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    kpi varchar(20) NOT NULL,
    month_start date NOT NULL,
    actual float NULL,
    budget float NULL,
    expected float NULL,
    forecast float NULL,
    PRIMARY KEY (node_id, kpi, month_start)
);
GO
IF OBJECT_ID('kpi.projection') IS NULL
CREATE TABLE kpi.projection (
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    kpi varchar(20) NOT NULL,
    fiscal_year int NOT NULL,
    ytd_actual float NULL,
    remaining_forecast float NULL,
    projected_fy_actual float NULL,
    annual_budget float NULL,
    projected_variance float NULL,
    PRIMARY KEY (node_id, kpi, fiscal_year)
);
GO
-- One row: which load and forecast run the portal shows.
IF OBJECT_ID('kpi.publication') IS NULL
CREATE TABLE kpi.publication (
    id tinyint NOT NULL PRIMARY KEY CHECK (id = 1),
    load_id varchar(80) NOT NULL,
    run_id varchar(80) NULL,
    closed_month date NOT NULL,
    model_version varchar(200) NULL,
    published_at datetime2(3) NOT NULL
);
GO
IF OBJECT_ID('kpi.app_user') IS NULL
CREATE TABLE kpi.app_user (
    user_id uniqueidentifier NOT NULL PRIMARY KEY,
    display_name nvarchar(200) NOT NULL,
    email nvarchar(254) NOT NULL,
    active bit NOT NULL DEFAULT 0,
    created_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
    last_seen_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME()
);
GO
IF OBJECT_ID('kpi.access_role') IS NULL
CREATE TABLE kpi.access_role (
    role_name nvarchar(100) NOT NULL PRIMARY KEY
);
GO
-- A scope covers the node and everything below it; kpi '*' covers every KPI.
IF OBJECT_ID('kpi.access_role_scope') IS NULL
CREATE TABLE kpi.access_role_scope (
    role_name nvarchar(100) NOT NULL REFERENCES kpi.access_role ON DELETE CASCADE,
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    kpi varchar(20) NOT NULL,
    PRIMARY KEY (role_name, node_id, kpi)
);
GO
IF OBJECT_ID('kpi.access_role_member') IS NULL
CREATE TABLE kpi.access_role_member (
    role_name nvarchar(100) NOT NULL REFERENCES kpi.access_role ON DELETE CASCADE,
    user_id uniqueidentifier NOT NULL REFERENCES kpi.app_user,
    PRIMARY KEY (role_name, user_id)
);
GO
IF OBJECT_ID('kpi.kpi') IS NULL
CREATE TABLE kpi.kpi (kpi varchar(20) NOT NULL PRIMARY KEY, unit varchar(10) NOT NULL);
GO
-- Every read of financial data for a person goes through this function.
CREATE OR ALTER FUNCTION kpi.visible(@user_id uniqueidentifier) RETURNS TABLE AS RETURN
    SELECT DISTINCT path.node_id, item.kpi
    FROM kpi.app_user AS person
    JOIN kpi.access_role_member AS member ON member.user_id = person.user_id
    JOIN kpi.access_role_scope AS scope ON scope.role_name = member.role_name
    JOIN kpi.node_path AS path ON path.ancestor_id = scope.node_id
    JOIN kpi.kpi AS item ON scope.kpi IN ('*', item.kpi)
    WHERE person.user_id = @user_id AND person.active = 1;
GO
-- The notifications table of the users: their favourite KPI, bucket and threshold.
IF OBJECT_ID('kpi.subscription') IS NULL
CREATE TABLE kpi.subscription (
    subscription_id uniqueidentifier NOT NULL PRIMARY KEY,
    user_id uniqueidentifier NOT NULL REFERENCES kpi.app_user,
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    kpi varchar(20) NOT NULL REFERENCES kpi.kpi,
    description nvarchar(200) NOT NULL,
    threshold_percent decimal(9, 4) NOT NULL CHECK (threshold_percent >= 0),
    direction varchar(6) NOT NULL CHECK (direction IN ('above', 'below', 'either')),
    minimum_delta decimal(19, 4) NOT NULL DEFAULT 0 CHECK (minimum_delta >= 0),
    enabled bit NOT NULL DEFAULT 1,
    version int NOT NULL DEFAULT 1,
    updated_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
    UNIQUE (user_id, node_id, kpi),
    INDEX ix_subscription_series (node_id, kpi)
);
GO
IF OBJECT_ID('kpi.anomaly') IS NULL
CREATE TABLE kpi.anomaly (
    anomaly_id uniqueidentifier NOT NULL PRIMARY KEY,
    load_id varchar(80) NOT NULL,
    run_id varchar(80) NOT NULL,
    node_id nvarchar(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
    kpi varchar(20) NOT NULL,
    month_start date NOT NULL,
    actual float NOT NULL,
    expected float NOT NULL,
    percentage_change float NULL,
    organisation_wide bit NOT NULL,
    explanation nvarchar(1000) NOT NULL,
    context nvarchar(600) NULL,
    forecast_origin datetime2(3) NOT NULL,
    detected_at datetime2(3) NOT NULL,
    superseded_at datetime2(3) NULL,
    INDEX ix_anomaly_series (node_id, kpi, month_start)
);
GO
-- The outbox: one row for each email that a subscription asked for.
IF OBJECT_ID('kpi.notification') IS NULL
CREATE TABLE kpi.notification (
    notification_id uniqueidentifier NOT NULL PRIMARY KEY,
    anomaly_id uniqueidentifier NOT NULL REFERENCES kpi.anomaly,
    subscription_id uniqueidentifier NOT NULL,
    user_id uniqueidentifier NOT NULL,
    description nvarchar(200) NOT NULL,
    threshold_percent decimal(9, 4) NOT NULL,
    direction varchar(6) NOT NULL,
    state varchar(30) NOT NULL,
    attempts int NOT NULL DEFAULT 0,
    next_attempt_at datetime2(3) NOT NULL,
    lease_until datetime2(3) NULL,
    operation_id uniqueidentifier NULL,
    last_error varchar(100) NULL,
    created_at datetime2(3) NOT NULL,
    -- When it last entered the queue as new work, so not after a retry.
    queued_at datetime2(3) NOT NULL,
    updated_at datetime2(3) NOT NULL,
    INDEX ix_notification_state (state, next_attempt_at),
    INDEX ix_notification_subscription (subscription_id, created_at)
);
GO
IF COL_LENGTH('kpi.notification', 'status_poll_order') IS NULL
    ALTER TABLE kpi.notification ADD status_poll_order bigint NULL;
GO
IF OBJECT_ID('kpi.notification_poll_sequence', 'SO') IS NULL
    EXEC('CREATE SEQUENCE kpi.notification_poll_sequence AS bigint START WITH 1 INCREMENT BY 1');
GO
IF OBJECT_ID('kpi.notification_poll_turn') IS NULL
CREATE TABLE kpi.notification_poll_turn (
    state varchar(30) NOT NULL PRIMARY KEY,
    last_order bigint NOT NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM kpi.notification_poll_turn WHERE state = 'provider_submission_unknown')
    INSERT kpi.notification_poll_turn VALUES ('provider_submission_unknown', 0);
IF NOT EXISTS (SELECT 1 FROM kpi.notification_poll_turn WHERE state = 'accepted')
    INSERT kpi.notification_poll_turn VALUES ('accepted', 0);
GO
-- Append-only history of every email decision, including discarded ones.
IF OBJECT_ID('kpi.notification_log') IS NULL
CREATE TABLE kpi.notification_log (
    log_id bigint IDENTITY NOT NULL PRIMARY KEY,
    notification_id uniqueidentifier NOT NULL,
    logged_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
    old_state varchar(30) NULL,
    new_state varchar(30) NOT NULL,
    attempt int NOT NULL,
    actor nvarchar(200) NOT NULL,
    reason nvarchar(500) NULL,
    INDEX ix_log_notification (notification_id)
);
GO
-- Append-only history of access, subscription and dead-letter actions by people.
IF OBJECT_ID('kpi.audit_log') IS NULL
CREATE TABLE kpi.audit_log (
    log_id bigint IDENTITY NOT NULL PRIMARY KEY,
    logged_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
    actor nvarchar(200) NOT NULL,
    action varchar(50) NOT NULL,
    target nvarchar(300) NOT NULL,
    details nvarchar(max) NULL
);
GO
IF OBJECT_ID('kpi.detection_run') IS NULL
CREATE TABLE kpi.detection_run (
    load_id varchar(80) NOT NULL PRIMARY KEY,
    completed_at datetime2(3) NOT NULL,
    changed_actuals int NOT NULL,
    without_forecast int NOT NULL,
    anomalies int NOT NULL,
    notifications int NOT NULL
);
GO
IF OBJECT_ID('kpi.admin_alert') IS NULL
CREATE TABLE kpi.admin_alert (
    alert_id bigint IDENTITY NOT NULL PRIMARY KEY,
    sent_at datetime2(3) NOT NULL,
    dead_letters int NOT NULL,
    oldest_age_minutes int NOT NULL
);
GO
-- Deletes expired history. The notebooks may run this, but cannot delete rows themselves.
CREATE OR ALTER PROCEDURE kpi.purge_history
    @notifications_before datetime2(3), @audit_before datetime2(3), @held nvarchar(max)
AS
BEGIN
    SET NOCOUNT ON; SET XACT_ABORT ON;
    -- A purge that reaches recent evidence is a mistake, whoever asks for it.
    IF @notifications_before > DATEADD(day, -1, SYSUTCDATETIME())
        OR @audit_before > DATEADD(day, -1, SYSUTCDATETIME())
        THROW 50001, 'The retention period is too short', 1;
    -- Loads and forecast runs under a legal hold.
    DECLARE @hold TABLE (id nvarchar(80) PRIMARY KEY);
    INSERT @hold SELECT DISTINCT value FROM OPENJSON(@held);
    BEGIN TRANSACTION;
    DELETE item FROM kpi.notification AS item
        JOIN kpi.anomaly AS event ON event.anomaly_id = item.anomaly_id
        WHERE item.updated_at < @notifications_before
          AND item.state IN ('delivered', 'suppressed', 'discarded')
          AND NOT EXISTS (SELECT 1 FROM @hold WHERE id IN (event.load_id, event.run_id));
    DECLARE @notifications int = @@ROWCOUNT;
    DELETE event FROM kpi.anomaly AS event
        WHERE event.detected_at < @notifications_before
          AND NOT EXISTS (SELECT 1 FROM @hold WHERE id IN (event.load_id, event.run_id))
          AND NOT EXISTS (
              SELECT 1 FROM kpi.notification AS item WHERE item.anomaly_id = event.anomaly_id);
    DECLARE @anomalies int = @@ROWCOUNT;
    -- The log of a notification outlives it, and stays while the notification exists.
    DELETE entry FROM kpi.notification_log AS entry
        WHERE entry.logged_at < @audit_before
          AND NOT EXISTS (
              SELECT 1 FROM kpi.notification AS item
              WHERE item.notification_id = entry.notification_id);
    DECLARE @logs int = @@ROWCOUNT;
    DELETE entry FROM kpi.audit_log AS entry
        WHERE entry.logged_at < @audit_before
          AND NOT EXISTS (
              SELECT 1 FROM kpi.notification AS item
              JOIN kpi.anomaly AS event ON event.anomaly_id = item.anomaly_id
              WHERE entry.action IN ('dead_letter_retry', 'dead_letter_discard')
                AND item.notification_id = TRY_CONVERT(uniqueidentifier, entry.target)
                AND EXISTS (SELECT 1 FROM @hold WHERE id IN (event.load_id, event.run_id))
          );
    SET @logs += @@ROWCOUNT;
    COMMIT;
    SELECT @notifications AS notifications, @anomalies AS anomalies, @logs AS logs;
END;
GO
MERGE kpi.kpi AS target
USING (VALUES ('Revenue', 'EUR'), ('GrossMargin', 'EUR'), ('ChargeableHours', 'Hours'),
    ('Billings', 'EUR'), ('Utilisation', 'Ratio'), ('DebtorDays', 'Days')) AS source (kpi, unit)
ON target.kpi = source.kpi
WHEN NOT MATCHED THEN INSERT (kpi, unit) VALUES (source.kpi, source.unit);
GO
IF DATABASE_PRINCIPAL_ID('kpi_job') IS NULL CREATE ROLE kpi_job;
IF DATABASE_PRINCIPAL_ID('kpi_portal') IS NULL CREATE ROLE kpi_portal;
GO
GRANT SELECT ON SCHEMA::kpi TO kpi_job;
GRANT INSERT, UPDATE, DELETE ON kpi.node TO kpi_job;
GRANT INSERT, UPDATE, DELETE ON kpi.node_path TO kpi_job;
GRANT INSERT, UPDATE, DELETE ON kpi.series_point TO kpi_job;
GRANT INSERT, UPDATE, DELETE ON kpi.projection TO kpi_job;
GRANT INSERT, UPDATE ON kpi.publication TO kpi_job;
GRANT INSERT ON kpi.anomaly TO kpi_job;
GRANT UPDATE ON kpi.anomaly (context, superseded_at) TO kpi_job;
GRANT INSERT, UPDATE ON kpi.notification TO kpi_job;
GRANT UPDATE ON OBJECT::kpi.notification_poll_sequence TO kpi_job;
GRANT UPDATE ON kpi.notification_poll_turn TO kpi_job;
GRANT INSERT ON kpi.notification_log TO kpi_job;
GRANT INSERT ON kpi.audit_log TO kpi_job;
GRANT INSERT ON kpi.detection_run TO kpi_job;
GRANT INSERT ON kpi.admin_alert TO kpi_job;
GRANT EXECUTE ON kpi.purge_history TO kpi_job;
GO
GRANT SELECT ON SCHEMA::kpi TO kpi_portal;
GRANT INSERT, UPDATE ON kpi.app_user TO kpi_portal;
GRANT INSERT, UPDATE, DELETE ON kpi.access_role TO kpi_portal;
GRANT INSERT, UPDATE, DELETE ON kpi.access_role_scope TO kpi_portal;
GRANT INSERT, UPDATE, DELETE ON kpi.access_role_member TO kpi_portal;
GRANT INSERT, UPDATE, DELETE ON kpi.subscription TO kpi_portal;
GRANT UPDATE ON kpi.notification
    (state, attempts, next_attempt_at, lease_until, operation_id, last_error, queued_at, updated_at)
    TO kpi_portal;
GRANT INSERT ON kpi.notification_log TO kpi_portal;
GRANT INSERT ON kpi.audit_log TO kpi_portal;
GO
