using '../shared.bicep'

param location = readEnvironmentVariable('KPI_LOCATION')
param alertEmails = filter(split(readEnvironmentVariable('KPI_ALERT_EMAILS'), ','), item => !empty(item))
param stageTrainerPrincipalId = readEnvironmentVariable('KPI_STAGE_TRAINER_PRINCIPAL_ID')
param stageWorkspacePrincipalId = readEnvironmentVariable('KPI_STAGE_WORKSPACE_PRINCIPAL_ID')
param prodTrainerPrincipalId = readEnvironmentVariable('KPI_PROD_TRAINER_PRINCIPAL_ID')
param prodWorkspacePrincipalId = readEnvironmentVariable('KPI_PROD_WORKSPACE_PRINCIPAL_ID')
param lockReleases = readEnvironmentVariable('KPI_LOCK_ARCHIVE', 'false') == 'true'
