import { roles, emailSenderRoleName } from 'roles.bicep'

@description('What the Fabric notebooks use outside Fabric: email, a private language model and their sign-in certificate.')
param prefix string
param suffix string
param location string
param tags object
param logAnalyticsWorkspaceId string
param actionGroupId string

@description('Object ID of the service principal of the notebook application.')
param appPrincipalId string

@description('Object ID of the Fabric workspace identity. It alone reads the certificate.')
param fabricPrincipalId string

@description('Where Communication Services keeps data at rest.')
param dataLocation string

@description('Your own sender domain. Empty uses a Microsoft domain with low sending limits, for tests.')
param emailDomain string

@description('Set it after the DNS records of the domain are verified. An unverified domain cannot be linked.')
param emailDomainVerified bool

@description('Empty deploys no language model; emails then use fixed text.')
param llmModelName string
param llmModelVersion string
param llmSku string
param llmCapacity int

@description('Fabric runs on its schedule, so silence means that it stopped.')
param scheduled bool

var ownDomain = !empty(emailDomain)
var linked = !ownDomain || emailDomainVerified
var useLlm = !empty(llmModelName)
var senderName = 'kpi-alerts'

resource emailService 'Microsoft.Communication/emailServices@2023-04-01' = {
  name: 'email-${prefix}-${suffix}'
  location: 'global'
  tags: tags
  properties: { dataLocation: dataLocation }
}

resource domain 'Microsoft.Communication/emailServices/domains@2023-04-01' = {
  parent: emailService
  name: ownDomain ? emailDomain : 'AzureManagedDomain'
  location: 'global'
  tags: tags
  properties: {
    domainManagement: ownDomain ? 'CustomerManaged' : 'AzureManaged'
    // Opening an email or a link must not be recorded.
    userEngagementTracking: 'Disabled'
  }
}

resource sender 'Microsoft.Communication/emailServices/domains/senderUsernames@2023-04-01' = if (ownDomain && emailDomainVerified) {
  parent: domain
  name: senderName
  properties: { username: senderName, displayName: 'KPI forecasts' }
}

// Communication Services has no private endpoint. Access keys are off, so only the
// notebook application can send.
resource communication 'Microsoft.Communication/communicationServices@2025-05-01' = {
  name: 'acs-${prefix}-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    dataLocation: dataLocation
    disableLocalAuth: true
    linkedDomains: linked ? [domain.id] : []
  }
}

resource sendEmail 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(communication.id, appPrincipalId, 'email-sender')
  scope: communication
  properties: {
    principalId: appPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      emailSenderRoleName(subscription().subscriptionId, prefix)
    )
  }
}

resource useSender 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(emailService.id, appPrincipalId, 'email-sender')
  scope: emailService
  properties: {
    principalId: appPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      emailSenderRoleName(subscription().subscriptionId, prefix)
    )
  }
}

resource emailLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: communication
  properties: { workspaceId: logAnalyticsWorkspaceId, logs: [{ categoryGroup: 'allLogs', enabled: true }] }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-${prefix}-nb-${take(suffix, 4)}'
  location: location
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'None' }
  }
}

resource readCertificate 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(fabricPrincipalId)) {
  name: guid(vault.id, fabricPrincipalId, 'keyVaultSecretsUser')
  scope: vault
  properties: {
    principalId: fabricPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsUser)
  }
}

resource vaultLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: vault
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'audit', enabled: true }]
  }
}

resource llm 'Microsoft.CognitiveServices/accounts@2025-09-01' = if (useLlm) {
  name: 'oai-${prefix}-${suffix}'
  location: location
  tags: tags
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: 'oai-${prefix}-${suffix}'
    disableLocalAuth: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny' }
    restrictOutboundNetworkAccess: true
    allowedFqdnList: []
    storedCompletionsDisabled: true
  }
}

resource llmDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-09-01' = if (useLlm) {
  parent: llm
  name: 'kpi-context'
  sku: { name: llmSku, capacity: llmCapacity }
  properties: {
    model: { format: 'OpenAI', name: llmModelName, version: llmModelVersion }
    versionUpgradeOption: 'NoAutoUpgrade'
  }
}

resource useModel 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (useLlm) {
  name: guid(llm.id, appPrincipalId, 'openAIUser')
  scope: llm
  properties: {
    principalId: appPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAIUser)
  }
}

resource llmLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (useLlm) {
  name: 'to-log-analytics'
  scope: llm
  properties: { workspaceId: logAnalyticsWorkspaceId, logs: [{ categoryGroup: 'audit', enabled: true }] }
}

// The hourly delivery job reads the certificate each time. This alert does not depend on
// Fabric, so it also covers a paused capacity.
resource fabricSilent 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'alert-${prefix}-fabric-silent'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'No Fabric job in three hours'
    description: 'The hourly delivery job did not run. Forecasts and emails may have stopped.'
    severity: 1
    enabled: scheduled
    scopes: [logAnalyticsWorkspaceId]
    evaluationFrequency: 'PT1H'
    windowSize: 'PT3H'
    skipQueryValidation: true
    criteria: {
      allOf: [
        {
          query: 'AZKVAuditLogs | where _ResourceId =~ "${vault.id}" | where OperationName == "SecretGet" and HttpStatusCode == 200'
          timeAggregation: 'Count'
          operator: 'LessThan'
          threshold: 1
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: [actionGroupId] }
  }
}

output vaultId string = vault.id
output domainRecords object = ownDomain ? domain.properties.verificationRecords : {}
output settings object = union(
  {
    NOTIFICATIONS_EMAIL_ENDPOINT: 'https://${communication.properties.hostName}'
    NOTIFICATIONS_SENDER_ADDRESS: ownDomain
      ? '${senderName}@${emailDomain}'
      : 'DoNotReply@${domain.properties.mailFromSenderDomain}'
    NOTIFICATIONS_INDEPENDENT_ACTION_GROUP_ID: actionGroupId
    FABRIC_KEY_VAULT_URL: vault.properties.vaultUri
  },
  useLlm
    ? {
        NOTIFICATIONS_LLM_ENDPOINT: llm!.properties.endpoint
        NOTIFICATIONS_LLM_DEPLOYMENT: llmDeployment.name
      }
    : {}
)
