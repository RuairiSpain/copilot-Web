using '../main.bicep'

// Identifiers come from the prod-infra GitHub environment, because the repository is public.
// Settings without a default are required and stop the build when they are missing.
param environmentName = 'prod'
param location = readEnvironmentVariable('KPI_LOCATION')
param alertEmails = filter(split(readEnvironmentVariable('KPI_ALERT_EMAILS'), ','), item => !empty(item))

param fabricWorkspaceId = readEnvironmentVariable('KPI_FABRIC_WORKSPACE_ID', '')
param fabricPrincipalId = readEnvironmentVariable('KPI_FABRIC_PRINCIPAL_ID', '')

param addressPrefix = readEnvironmentVariable('KPI_ADDRESS_PREFIX', '10.60.2.0/24')
param operatorPrefixes = filter(split(readEnvironmentVariable('KPI_OPERATOR_PREFIXES', ''), ','), item => !empty(item))
param evaluatorPrefixes = filter(
  split(readEnvironmentVariable('KPI_EVALUATOR_PREFIXES', ''), ','),
  item => !empty(item)
)
param portalPrefixes = filter(split(readEnvironmentVariable('KPI_PORTAL_PREFIXES', ''), ','), item => !empty(item))
param hubVirtualNetworkId = readEnvironmentVariable('KPI_HUB_VNET_ID', '')
param dnsZoneResourceGroupId = readEnvironmentVariable('KPI_DNS_ZONE_RESOURCE_GROUP_ID', '')
param releaseStorageId = readEnvironmentVariable('KPI_RELEASE_STORAGE_ID', '')

param storageSku = 'Standard_ZRS'
param customerManagedKeys = true
param logRetentionDays = 365
param archiveRetentionDays = 2555
param lockArchive = readEnvironmentVariable('KPI_LOCK_ARCHIVE', 'false') == 'true'

param trainerMaxNodes = 8
param monthlyBudget = int(readEnvironmentVariable('KPI_MONTHLY_BUDGET', '0'))
param budgetStartDate = readEnvironmentVariable('KPI_BUDGET_START_DATE', '')

// Email, language model and dashboards. docs/deployment.md gives the order.
param notebookAppPrincipalId = readEnvironmentVariable('KPI_NOTEBOOK_APP_PRINCIPAL_ID', '')
param emailDataLocation = readEnvironmentVariable('KPI_EMAIL_DATA_LOCATION', 'Europe')
param emailDomain = readEnvironmentVariable('KPI_EMAIL_DOMAIN', '')
param emailDomainVerified = readEnvironmentVariable('KPI_EMAIL_DOMAIN_VERIFIED', 'false') == 'true'
param llmModelName = readEnvironmentVariable('KPI_LLM_MODEL_NAME', '')
param llmModelVersion = readEnvironmentVariable('KPI_LLM_MODEL_VERSION', '')
param fabricScheduled = readEnvironmentVariable('KPI_FABRIC_SCHEDULED', 'false') == 'true'
param fabricSqlServer = readEnvironmentVariable('KPI_FABRIC_SQL_SERVER', '')
param fabricSqlDatabase = readEnvironmentVariable('KPI_FABRIC_SQL_DATABASE', '')
param portalSignInClientId = readEnvironmentVariable('KPI_PORTAL_SIGN_IN_CLIENT_ID', '')
param portalImageDigest = readEnvironmentVariable('KPI_PORTAL_IMAGE_DIGEST', '')
param portalUserDomains = filter(
  split(readEnvironmentVariable('KPI_PORTAL_USER_DOMAINS', ''), ','),
  item => !empty(item)
)
param portalInstances = 2
