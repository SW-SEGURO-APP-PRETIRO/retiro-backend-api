-- Inicializacion idempotente de las 9 bases de datos logicas y 9 logins confinados.
-- Las contrasenas provienen exclusivamente de variables de entorno consumidas por sqlcmd.
SET NOCOUNT ON;
SET XACT_ABORT ON;
GO

USE [master];
GO

DECLARE @missing NVARCHAR(MAX) = N'';

IF NULLIF(N'$(DB_AUTH_PASSWORD)', N'') IS NULL
   OR N'$(DB_AUTH_PASSWORD)' = N'$' + N'(DB_AUTH_PASSWORD)'
    SET @missing = @missing + N' DB_AUTH_PASSWORD';

IF NULLIF(N'$(DB_INSTITUCIONES_PASSWORD)', N'') IS NULL
   OR N'$(DB_INSTITUCIONES_PASSWORD)' = N'$' + N'(DB_INSTITUCIONES_PASSWORD)'
    SET @missing = @missing + N' DB_INSTITUCIONES_PASSWORD';

IF NULLIF(N'$(DB_IDENTIDADES_PASSWORD)', N'') IS NULL
   OR N'$(DB_IDENTIDADES_PASSWORD)' = N'$' + N'(DB_IDENTIDADES_PASSWORD)'
    SET @missing = @missing + N' DB_IDENTIDADES_PASSWORD';

IF NULLIF(N'$(DB_ESTUDIANTES_PASSWORD)', N'') IS NULL
   OR N'$(DB_ESTUDIANTES_PASSWORD)' = N'$' + N'(DB_ESTUDIANTES_PASSWORD)'
    SET @missing = @missing + N' DB_ESTUDIANTES_PASSWORD';

IF NULLIF(N'$(DB_CUIDADORES_PASSWORD)', N'') IS NULL
   OR N'$(DB_CUIDADORES_PASSWORD)' = N'$' + N'(DB_CUIDADORES_PASSWORD)'
    SET @missing = @missing + N' DB_CUIDADORES_PASSWORD';

IF NULLIF(N'$(DB_RETIROS_PASSWORD)', N'') IS NULL
   OR N'$(DB_RETIROS_PASSWORD)' = N'$' + N'(DB_RETIROS_PASSWORD)'
    SET @missing = @missing + N' DB_RETIROS_PASSWORD';

IF NULLIF(N'$(DB_NOTIFICACIONES_PASSWORD)', N'') IS NULL
   OR N'$(DB_NOTIFICACIONES_PASSWORD)' = N'$' + N'(DB_NOTIFICACIONES_PASSWORD)'
    SET @missing = @missing + N' DB_NOTIFICACIONES_PASSWORD';

IF NULLIF(N'$(DB_CHAT_PASSWORD)', N'') IS NULL
   OR N'$(DB_CHAT_PASSWORD)' = N'$' + N'(DB_CHAT_PASSWORD)'
    SET @missing = @missing + N' DB_CHAT_PASSWORD';

IF NULLIF(N'$(DB_AUDITORIA_PASSWORD)', N'') IS NULL
   OR N'$(DB_AUDITORIA_PASSWORD)' = N'$' + N'(DB_AUDITORIA_PASSWORD)'
    SET @missing = @missing + N' DB_AUDITORIA_PASSWORD';

IF NULLIF(N'$(DB_AUDITORIA_MIGRATOR_PASSWORD)', N'') IS NULL
   OR N'$(DB_AUDITORIA_MIGRATOR_PASSWORD)' = N'$' + N'(DB_AUDITORIA_MIGRATOR_PASSWORD)'
    SET @missing = @missing + N' DB_AUDITORIA_MIGRATOR_PASSWORD';

IF @missing <> N''
BEGIN
    DECLARE @msg NVARCHAR(2048) = N'sql-init: faltan variables de entorno requeridas:' + @missing;
    THROW 50001, @msg, 1;
END;
GO

-- Fase 1: Creacion idempotente de las 9 bases de datos aisladas (Database-per-Service)
IF DB_ID(N'db_auth') IS NULL
BEGIN
    CREATE DATABASE [db_auth];
END;
GO

IF DB_ID(N'db_instituciones') IS NULL
BEGIN
    CREATE DATABASE [db_instituciones];
END;
GO

IF DB_ID(N'db_identidades') IS NULL
BEGIN
    CREATE DATABASE [db_identidades];
END;
GO

IF DB_ID(N'db_estudiantes') IS NULL
BEGIN
    CREATE DATABASE [db_estudiantes];
END;
GO

IF DB_ID(N'db_cuidadores') IS NULL
BEGIN
    CREATE DATABASE [db_cuidadores];
END;
GO

IF DB_ID(N'db_retiros') IS NULL
BEGIN
    CREATE DATABASE [db_retiros];
END;
GO

IF DB_ID(N'db_notificaciones') IS NULL
BEGIN
    CREATE DATABASE [db_notificaciones];
END;
GO

IF DB_ID(N'db_chat') IS NULL
BEGIN
    CREATE DATABASE [db_chat];
END;
GO

IF DB_ID(N'db_auditoria') IS NULL
BEGIN
    CREATE DATABASE [db_auditoria];
END;
GO

-- Fase 2: Creacion/actualizacion idempotente de los 9 logins y usuarios confinados

-- 1. ms-auth -> db_auth / usr_auth
USE [master];
GO
IF SUSER_ID(N'usr_auth') IS NULL
BEGIN
    CREATE LOGIN [usr_auth]
        WITH PASSWORD = N'$(DB_AUTH_PASSWORD)',
             DEFAULT_DATABASE = [db_auth],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_auth]
        WITH PASSWORD = N'$(DB_AUTH_PASSWORD)',
             DEFAULT_DATABASE = [db_auth],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_auth];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_auth') IS NULL
BEGIN
    CREATE USER [usr_auth] FOR LOGIN [usr_auth] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_auth] WITH LOGIN = [usr_auth], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_auth')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_auth];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 2. ms-instituciones -> db_instituciones / usr_instituciones
USE [master];
GO
IF SUSER_ID(N'usr_instituciones') IS NULL
BEGIN
    CREATE LOGIN [usr_instituciones]
        WITH PASSWORD = N'$(DB_INSTITUCIONES_PASSWORD)',
             DEFAULT_DATABASE = [db_instituciones],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_instituciones]
        WITH PASSWORD = N'$(DB_INSTITUCIONES_PASSWORD)',
             DEFAULT_DATABASE = [db_instituciones],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_instituciones];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_instituciones') IS NULL
BEGIN
    CREATE USER [usr_instituciones] FOR LOGIN [usr_instituciones] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_instituciones] WITH LOGIN = [usr_instituciones], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_instituciones')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_instituciones];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 3. ms-identidades -> db_identidades / usr_identidades
USE [master];
GO
IF SUSER_ID(N'usr_identidades') IS NULL
BEGIN
    CREATE LOGIN [usr_identidades]
        WITH PASSWORD = N'$(DB_IDENTIDADES_PASSWORD)',
             DEFAULT_DATABASE = [db_identidades],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_identidades]
        WITH PASSWORD = N'$(DB_IDENTIDADES_PASSWORD)',
             DEFAULT_DATABASE = [db_identidades],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_identidades];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_identidades') IS NULL
BEGIN
    CREATE USER [usr_identidades] FOR LOGIN [usr_identidades] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_identidades] WITH LOGIN = [usr_identidades], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_identidades')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_identidades];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 4. ms-estudiantes -> db_estudiantes / usr_estudiantes
USE [master];
GO
IF SUSER_ID(N'usr_estudiantes') IS NULL
BEGIN
    CREATE LOGIN [usr_estudiantes]
        WITH PASSWORD = N'$(DB_ESTUDIANTES_PASSWORD)',
             DEFAULT_DATABASE = [db_estudiantes],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_estudiantes]
        WITH PASSWORD = N'$(DB_ESTUDIANTES_PASSWORD)',
             DEFAULT_DATABASE = [db_estudiantes],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_estudiantes];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_estudiantes') IS NULL
BEGIN
    CREATE USER [usr_estudiantes] FOR LOGIN [usr_estudiantes] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_estudiantes] WITH LOGIN = [usr_estudiantes], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_estudiantes')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_estudiantes];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 5. ms-cuidadores -> db_cuidadores / usr_cuidadores
USE [master];
GO
IF SUSER_ID(N'usr_cuidadores') IS NULL
BEGIN
    CREATE LOGIN [usr_cuidadores]
        WITH PASSWORD = N'$(DB_CUIDADORES_PASSWORD)',
             DEFAULT_DATABASE = [db_cuidadores],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_cuidadores]
        WITH PASSWORD = N'$(DB_CUIDADORES_PASSWORD)',
             DEFAULT_DATABASE = [db_cuidadores],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_cuidadores];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_cuidadores') IS NULL
BEGIN
    CREATE USER [usr_cuidadores] FOR LOGIN [usr_cuidadores] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_cuidadores] WITH LOGIN = [usr_cuidadores], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_cuidadores')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_cuidadores];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 6. ms-retiros -> db_retiros / usr_retiros
USE [master];
GO
IF SUSER_ID(N'usr_retiros') IS NULL
BEGIN
    CREATE LOGIN [usr_retiros]
        WITH PASSWORD = N'$(DB_RETIROS_PASSWORD)',
             DEFAULT_DATABASE = [db_retiros],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_retiros]
        WITH PASSWORD = N'$(DB_RETIROS_PASSWORD)',
             DEFAULT_DATABASE = [db_retiros],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_retiros];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_retiros') IS NULL
BEGIN
    CREATE USER [usr_retiros] FOR LOGIN [usr_retiros] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_retiros] WITH LOGIN = [usr_retiros], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_retiros')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_retiros];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 7. ms-notificaciones -> db_notificaciones / usr_notificaciones
USE [master];
GO
IF SUSER_ID(N'usr_notificaciones') IS NULL
BEGIN
    CREATE LOGIN [usr_notificaciones]
        WITH PASSWORD = N'$(DB_NOTIFICACIONES_PASSWORD)',
             DEFAULT_DATABASE = [db_notificaciones],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_notificaciones]
        WITH PASSWORD = N'$(DB_NOTIFICACIONES_PASSWORD)',
             DEFAULT_DATABASE = [db_notificaciones],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_notificaciones];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_notificaciones') IS NULL
BEGIN
    CREATE USER [usr_notificaciones] FOR LOGIN [usr_notificaciones] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_notificaciones] WITH LOGIN = [usr_notificaciones], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_notificaciones')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_notificaciones];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 8. ms-chat -> db_chat / usr_chat
USE [master];
GO
IF SUSER_ID(N'usr_chat') IS NULL
BEGIN
    CREATE LOGIN [usr_chat]
        WITH PASSWORD = N'$(DB_CHAT_PASSWORD)',
             DEFAULT_DATABASE = [db_chat],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_chat]
        WITH PASSWORD = N'$(DB_CHAT_PASSWORD)',
             DEFAULT_DATABASE = [db_chat],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_chat];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_chat') IS NULL
BEGIN
    CREATE USER [usr_chat] FOR LOGIN [usr_chat] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_chat] WITH LOGIN = [usr_chat], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_chat')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_chat];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

-- 9. ms-auditoria -> db_auditoria / usr_auditoria (minimos privilegios, sin db_owner) + usr_auditoria_migrator (solo migraciones, #38)
USE [master];
GO
IF SUSER_ID(N'usr_auditoria') IS NULL
BEGIN
    CREATE LOGIN [usr_auditoria]
        WITH PASSWORD = N'$(DB_AUDITORIA_PASSWORD)',
             DEFAULT_DATABASE = [db_auditoria],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_auditoria]
        WITH PASSWORD = N'$(DB_AUDITORIA_PASSWORD)',
             DEFAULT_DATABASE = [db_auditoria],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
IF SUSER_ID(N'usr_auditoria_migrator') IS NULL
BEGIN
    CREATE LOGIN [usr_auditoria_migrator]
        WITH PASSWORD = N'$(DB_AUDITORIA_MIGRATOR_PASSWORD)',
             DEFAULT_DATABASE = [db_auditoria],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END
ELSE
BEGIN
    ALTER LOGIN [usr_auditoria_migrator]
        WITH PASSWORD = N'$(DB_AUDITORIA_MIGRATOR_PASSWORD)',
             DEFAULT_DATABASE = [db_auditoria],
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF;
END;
GO

USE [db_auditoria];
GO
IF DATABASE_PRINCIPAL_ID(N'usr_auditoria_migrator') IS NULL
BEGIN
    CREATE USER [usr_auditoria_migrator] FOR LOGIN [usr_auditoria_migrator] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_auditoria_migrator] WITH LOGIN = [usr_auditoria_migrator], DEFAULT_SCHEMA = [dbo];
END;
IF NOT EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_auditoria_migrator')
)
BEGIN
    ALTER ROLE [db_owner] ADD MEMBER [usr_auditoria_migrator];
END;
IF DATABASE_PRINCIPAL_ID(N'usr_auditoria') IS NULL
BEGIN
    CREATE USER [usr_auditoria] FOR LOGIN [usr_auditoria] WITH DEFAULT_SCHEMA = [dbo];
END
ELSE
BEGIN
    ALTER USER [usr_auditoria] WITH LOGIN = [usr_auditoria], DEFAULT_SCHEMA = [dbo];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_role_members AS drm
    WHERE drm.role_principal_id = DATABASE_PRINCIPAL_ID(N'db_owner')
      AND drm.member_principal_id = DATABASE_PRINCIPAL_ID(N'usr_auditoria')
)
BEGIN
    ALTER ROLE [db_owner] DROP MEMBER [usr_auditoria];
END;
GRANT SELECT, INSERT ON SCHEMA::[dbo] TO [usr_auditoria];
IF OBJECT_ID(N'dbo.core_eventoauditoria', N'U') IS NOT NULL
BEGIN
    DENY UPDATE, DELETE, ALTER ON OBJECT::[dbo].[core_eventoauditoria] TO [usr_auditoria];
END;
IF OBJECT_ID(N'dbo.core_ultimoeventoconocido', N'U') IS NOT NULL
BEGIN
    GRANT UPDATE ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];
    DENY DELETE, ALTER ON OBJECT::[dbo].[core_ultimoeventoconocido] TO [usr_auditoria];
END;
IF EXISTS (
    SELECT 1
    FROM sys.database_permissions
    WHERE grantee_principal_id = DATABASE_PRINCIPAL_ID(N'guest')
      AND permission_name = N'CONNECT'
      AND state = N'G'
)
BEGIN
    REVOKE CONNECT FROM [guest];
END;
GO

USE [master];
PRINT N'sql-init: 9 bases de datos y logins confinados verificados.';
GO
