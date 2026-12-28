@description('One environment: network, evidence stores, registry and two isolated Azure ML workspaces.')
param environmentName 'dev' | 'stage' | 'prod'
param location string = resourceGroup().location

@minLength(2)
@maxLength(5)
param workload string = 'kpi'

@description('Created by bootstrap.bicep. The deployment identity can only read and attach these identities.')
param identityResourceGroup string = 'rg-${workload}-${environmentName}-identity'

@description('Holds the workbook and holdout truth, apart from everything the training team uses.')
param evaluatorResourceGroup string = 'rg-${workload}-${environmentName}-evaluator'

param addressPrefix string
param operatorPrefixes string[] = []
param evaluatorPrefixes string[] = []

@description('Networks of the people who use the dashboards.')
param portalPrefixes string[] = []
param hubVirtualNetworkId string = ''
param dnsZoneResourceGroupId string = ''

@description('Existing Fabric workspace and the object ID of its workspace identity.')
param fabricWorkspaceId string = ''
param fabricPrincipalId string = ''

@description('Object ID of the service principal of the notebook application. Empty deploys no email service.')
param notebookAppPrincipalId string = ''
param emailDataLocation string = 'Europe'

@description('Your own sender domain. Empty uses a Microsoft test domain, which Prod must not use.')
param emailDomain string = ''
param emailDomainVerified bool = false

@description('Empty deploys no language model.')
param llmModelName string = ''
param llmModelVersion string = ''
param llmSku string = 'DataZoneStandard'
param llmCapacity int = 10

@description('Turns on the alert for a silent Fabric. Set it together with fabric.schedule_enabled.')
param fabricScheduled bool = false

@description('The dashboards are deployed when all of these are set.')
param portalSignInClientId string = ''
param portalImageDigest string = ''
param portalUserDomains string[] = []
param fabricSqlServer string = ''
param fabricSqlDatabase string = ''
param portalInstances int = 1

@description('Output of shared.bicep. Empty until the release store exists; ignored in Dev.')
param releaseStorageId string = ''

@minLength(1)
param alertEmails string[]
param logRetentionDays int
param archiveRetentionDays int

@description('Irreversible. Enable it only after the records owner approves the retention period.')
param lockArchive bool = false
param softDeleteDays int = 30
param storageSku string
param customerManagedKeys bool
param trainerVmSize string = 'Standard_D4ds_v5'
param scorerVmSize string = 'Standard_D4ds_v5'
param trainerMaxNodes int
param scorerMaxNodes int = 2

@description('0 creates no budget. The start date must be the first day of a month and must not change later.')
param monthlyBudget int = 0
param budgetStartDate string = ''

var prefix = '${workload}-${environmentName}'
var suffix = take(uniqueString(subscription().id, workload, environmentName), 8)
var tags = { workload: 'pwc-kpi-forecasting', environment: environmentName, managedBy: 'bicep' }
var useFabric = !empty(fabricWorkspaceId) && !empty(fabricPrincipalId)
var useRelease = environmentName != 'dev' && !empty(releaseStorageId)
var useNotifications = !empty(notebookAppPrincipalId)
var usePortal = !empty(portalSignInClientId) && !empty(portalImageDigest) && !empty(portalUserDomains) && !empty(fabricSqlServer) && !empty(fabricSqlDatabase)
var releaseStorageName = useRelease ? last(split(releaseStorageId, '/')) : 'none'
var storageNames = {
  lake: 'st${workload}${environmentName}lake${suffix}'
  archive: 'st${workload}${environmentName}arch${suffix}'
  work: 'st${workload}${environmentName}work${suffix}'
  evaluator: 'st${workload}${environmentName}eval${suffix}'
  evaluatorWork: 'st${workload}${environmentName}evwk${suffix}'
}

func identityName(prefix string, role string) string => 'id-${prefix}-${role}'

resource workspaceIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'workspace')
  scope: resourceGroup(identityResourceGroup)
}

resource evaluatorWorkspaceIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'evaluator-workspace')
  scope: resourceGroup(identityResourceGroup)
}

resource trainer 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'trainer')
  scope: resourceGroup(identityResourceGroup)
}

resource scorer 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'scorer')
  scope: resourceGroup(identityResourceGroup)
}

resource evaluator 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'evaluator')
  scope: resourceGroup(identityResourceGroup)
}

resource encryptionIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'encryption')
  scope: resourceGroup(identityResourceGroup)
}

resource portalIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'portal')
  scope: resourceGroup(identityResourceGroup)
}

resource githubOperations 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'github-ops')
  scope: resourceGroup(identityResourceGroup)
}

resource githubEvaluator 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName(prefix, 'github-evaluator')
  scope: resourceGroup(identityResourceGroup)
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: { prefix: prefix, location: location, tags: tags, retentionDays: logRetentionDays, alertEmails: alertEmails }
}

module network 'modules/network.bicep' = {
  name: 'network'
  params: {
    prefix: prefix
    location: location
    tags: tags
    addressPrefix: addressPrefix
    operatorPrefixes: operatorPrefixes
    evaluatorPrefixes: evaluatorPrefixes
    portalPrefixes: portalPrefixes
    hubVirtualNetworkId: hubVirtualNetworkId
    dnsZoneResourceGroupId: dnsZoneResourceGroupId
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
  }
}

module encryption 'modules/encryption.bicep' = if (customerManagedKeys) {
  name: 'encryption'
  params: {
    name: 'kv-${prefix}-key-${take(suffix, 4)}'
    location: location
    tags: tags
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    encryptionPrincipalId: encryptionIdentity.properties.principalId
  }
}

var encryptionKeyUri = customerManagedKeys ? encryption!.outputs.keyUri : ''

module registry 'modules/registry.bicep' = {
  name: 'registry'
  params: {
    name: 'cr${workload}${environmentName}${suffix}'
    location: location
    tags: tags
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    access: [
      { principalId: trainer.properties.principalId, role: 'acrPull' }
      { principalId: scorer.properties.principalId, role: 'acrPull' }
      { principalId: evaluator.properties.principalId, role: 'acrPull' }
      { principalId: portalIdentity.properties.principalId, role: 'acrPull' }
      { principalId: githubOperations.properties.principalId, role: 'acrImporter' }
      { principalId: workspaceIdentity.properties.principalId, role: 'contributor' }
      { principalId: workspaceIdentity.properties.principalId, role: 'networkConnectionApprover' }
      { principalId: evaluatorWorkspaceIdentity.properties.principalId, role: 'contributor' }
      { principalId: evaluatorWorkspaceIdentity.properties.principalId, role: 'networkConnectionApprover' }
    ]
  }
}

module lake 'modules/storage.bicep' = {
  name: 'lake'
  params: {
    name: storageNames.lake
    location: location
    tags: tags
    containers: ['published', 'snapshots', 'forecasts']
    softDeleteDays: softDeleteDays
    sku: storageSku
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    fabricWorkspaceIds: useFabric ? [fabricWorkspaceId] : []
    encryptionKeyUri: encryptionKeyUri
    encryptionIdentityId: encryptionIdentity.id
    access: concat(
      [
        { principalId: trainer.properties.principalId, container: 'published', role: 'blobReader' }
        { principalId: trainer.properties.principalId, container: 'forecasts', role: 'blobContributor' }
        { principalId: scorer.properties.principalId, container: 'snapshots', role: 'blobReader' }
        { principalId: scorer.properties.principalId, container: 'forecasts', role: 'blobContributor' }
        { principalId: evaluator.properties.principalId, container: 'published', role: 'blobContributor' }
        { principalId: evaluator.properties.principalId, container: 'forecasts', role: 'blobReader' }
      ],
      useFabric
        ? [
            { principalId: fabricPrincipalId, container: 'snapshots', role: 'blobContributor' }
            { principalId: fabricPrincipalId, container: 'forecasts', role: 'blobReader' }
          ]
        : []
    )
    accountAccess: concat(
      [
        { principalId: workspaceIdentity.properties.principalId, role: 'networkConnectionApprover' }
        { principalId: evaluatorWorkspaceIdentity.properties.principalId, role: 'networkConnectionApprover' }
      ],
      useFabric ? [{ principalId: fabricPrincipalId, role: 'blobDelegator' }] : []
    )
  }
}

module archive 'modules/storage.bicep' = {
  name: 'archive'
  params: {
    name: storageNames.archive
    location: location
    tags: tags
    containers: ['archive']
    // Version-level immutability is not available with a hierarchical namespace.
    hierarchicalNamespace: false
    immutabilityDays: archiveRetentionDays
    lockImmutability: lockArchive
    softDeleteDays: softDeleteDays
    sku: storageSku
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    encryptionKeyUri: encryptionKeyUri
    encryptionIdentityId: encryptionIdentity.id
    access: [{ principalId: scorer.properties.principalId, container: 'archive', role: 'blobContributor' }]
    accountAccess: [{ principalId: workspaceIdentity.properties.principalId, role: 'networkConnectionApprover' }]
  }
}

// Only evaluator identities have a role or a network path here.
module evaluatorStorage 'modules/storage.bicep' = {
  name: 'evaluator-storage'
  scope: resourceGroup(evaluatorResourceGroup)
  params: {
    name: storageNames.evaluator
    location: location
    tags: tags
    containers: ['intake', 'truth']
    softDeleteDays: softDeleteDays
    sku: storageSku
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    encryptionKeyUri: encryptionKeyUri
    encryptionIdentityId: encryptionIdentity.id
    access: [
      { principalId: evaluator.properties.principalId, container: 'intake', role: 'blobReader' }
      { principalId: evaluator.properties.principalId, container: 'truth', role: 'blobContributor' }
    ]
    accountAccess: [
      { principalId: evaluatorWorkspaceIdentity.properties.principalId, role: 'networkConnectionApprover' }
    ]
  }
}

module workspace 'modules/workspace.bicep' = {
  name: 'workspace'
  params: {
    prefix: prefix
    name: 'mlw-${prefix}'
    vaultName: 'kv-${prefix}-${take(suffix, 6)}'
    storageName: storageNames.work
    location: location
    tags: tags
    storageSku: storageSku
    softDeleteDays: softDeleteDays
    encryptionKeyUri: encryptionKeyUri
    encryptionIdentityId: encryptionIdentity.id
    identityId: workspaceIdentity.id
    identityPrincipalId: workspaceIdentity.properties.principalId
    registryId: registry.outputs.id
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    jobSubmitters: concat([githubOperations.properties.principalId], useNotifications ? [notebookAppPrincipalId] : [])
    clusters: [
      {
        name: 'trainer'
        vmSize: trainerVmSize
        maxNodes: trainerMaxNodes
        identityId: trainer.id
        principalId: trainer.properties.principalId
      }
      {
        name: 'scorer'
        vmSize: scorerVmSize
        maxNodes: scorerMaxNodes
        identityId: scorer.id
        principalId: scorer.properties.principalId
      }
    ]
    datastores: concat(
      [
        { name: 'published', account: storageNames.lake, container: 'published', hierarchicalNamespace: true }
        { name: 'snapshots', account: storageNames.lake, container: 'snapshots', hierarchicalNamespace: true }
        { name: 'forecasts', account: storageNames.lake, container: 'forecasts', hierarchicalNamespace: true }
        { name: 'archive', account: storageNames.archive, container: 'archive', hierarchicalNamespace: false }
      ],
      useRelease
        ? [{ name: 'releases', account: releaseStorageName, container: 'releases', hierarchicalNamespace: false }]
        : []
    )
    privateTargets: concat(
      [
        { name: 'lake-blob', id: lake.outputs.id, group: 'blob' }
        { name: 'lake-dfs', id: lake.outputs.id, group: 'dfs' }
        { name: 'archive-blob', id: archive.outputs.id, group: 'blob' }
      ],
      useRelease ? [{ name: 'releases-blob', id: releaseStorageId, group: 'blob' }] : []
    )
    subnetId: network.outputs.endpointSubnetId
    zoneIds: network.outputs.zoneIds
  }
}

module evaluatorWorkspace 'modules/workspace.bicep' = {
  name: 'evaluator-workspace'
  scope: resourceGroup(evaluatorResourceGroup)
  params: {
    prefix: '${prefix}-eval'
    name: 'mlw-${prefix}-eval'
    vaultName: 'kv-${prefix}-ev-${take(suffix, 4)}'
    storageName: storageNames.evaluatorWork
    location: location
    tags: tags
    storageSku: storageSku
    softDeleteDays: softDeleteDays
    encryptionKeyUri: encryptionKeyUri
    encryptionIdentityId: encryptionIdentity.id
    identityId: evaluatorWorkspaceIdentity.id
    identityPrincipalId: evaluatorWorkspaceIdentity.properties.principalId
    registryId: registry.outputs.id
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    jobSubmitters: [githubEvaluator.properties.principalId]
    clusters: [
      {
        name: 'evaluator'
        vmSize: scorerVmSize
        maxNodes: 1
        identityId: evaluator.id
        principalId: evaluator.properties.principalId
      }
    ]
    datastores: [
      { name: 'intake', account: storageNames.evaluator, container: 'intake', hierarchicalNamespace: true }
      { name: 'truth', account: storageNames.evaluator, container: 'truth', hierarchicalNamespace: true }
      { name: 'published', account: storageNames.lake, container: 'published', hierarchicalNamespace: true }
      { name: 'forecasts', account: storageNames.lake, container: 'forecasts', hierarchicalNamespace: true }
    ]
    privateTargets: [
      { name: 'evaluator-blob', id: evaluatorStorage.outputs.id, group: 'blob' }
      { name: 'evaluator-dfs', id: evaluatorStorage.outputs.id, group: 'dfs' }
      { name: 'lake-blob', id: lake.outputs.id, group: 'blob' }
      { name: 'lake-dfs', id: lake.outputs.id, group: 'dfs' }
    ]
    subnetId: network.outputs.evaluatorSubnetId
    zoneIds: network.outputs.zoneIds
  }
}

// Evaluators upload the approved workbook and read holdout reports through these.
module evaluatorEndpoints 'modules/privateEndpoint.bicep' = [
  for group in ['blob', 'dfs']: {
    name: 'evaluator-data-${group}'
    scope: resourceGroup(evaluatorResourceGroup)
    params: {
      name: 'pe-${prefix}-evaluator-data-${group}'
      location: location
      tags: tags
      subnetId: network.outputs.evaluatorSubnetId
      targetId: evaluatorStorage.outputs.id
      groupId: group
      dnsZoneIds: [network.outputs.zoneIds[group]]
    }
  }
]

module alerts 'modules/alerts.bicep' = {
  name: 'alerts'
  params: {
    prefix: prefix
    location: location
    tags: tags
    actionGroupId: monitoring.outputs.actionGroupId
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    workspaceId: workspace.outputs.id
    evaluatorStorageName: evaluatorStorage.outputs.name
  }
}

module notifications 'modules/notifications.bicep' = if (useNotifications) {
  name: 'notifications'
  params: {
    prefix: prefix
    suffix: take(suffix, 6)
    location: location
    tags: tags
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    actionGroupId: monitoring.outputs.actionGroupId
    appPrincipalId: notebookAppPrincipalId
    fabricPrincipalId: useFabric ? fabricPrincipalId : ''
    dataLocation: emailDataLocation
    emailDomain: emailDomain
    emailDomainVerified: emailDomainVerified
    llmModelName: llmModelName
    llmModelVersion: llmModelVersion
    llmSku: llmSku
    llmCapacity: llmCapacity
    scheduled: fabricScheduled
  }
}

// Administrators create and renew the certificate through this endpoint.
module notebookVaultEndpoint 'modules/privateEndpoint.bicep' = if (useNotifications) {
  name: 'notebook-vault-endpoint'
  params: {
    name: 'pe-${prefix}-notebook-vault'
    location: location
    tags: tags
    subnetId: network.outputs.endpointSubnetId
    targetId: notifications!.outputs.vaultId
    groupId: 'vault'
    dnsZoneIds: [network.outputs.zoneIds.vault]
  }
}

module portalRegistryEndpoint 'modules/privateEndpoint.bicep' = if (usePortal) {
  name: 'portal-registry-endpoint'
  params: {
    name: 'pe-${prefix}-portal-registry'
    location: location
    tags: tags
    subnetId: network.outputs.portalEndpointSubnetId
    targetId: registry.outputs.id
    groupId: 'registry'
    dnsZoneIds: [network.outputs.zoneIds.registry]
  }
}

module portal 'modules/portal.bicep' = if (usePortal) {
  name: 'portal'
  // The web app pulls its image through this endpoint.
  dependsOn: [portalRegistryEndpoint]
  params: {
    prefix: prefix
    name: 'app-${prefix}-${suffix}'
    location: location
    tags: tags
    environmentName: environmentName
    logAnalyticsWorkspaceId: monitoring.outputs.logAnalyticsWorkspaceId
    actionGroupId: monitoring.outputs.actionGroupId
    identityId: portalIdentity.id
    identityClientId: portalIdentity.properties.clientId
    registryName: registry.outputs.name
    imageDigest: portalImageDigest
    signInClientId: portalSignInClientId
    recipientDomains: portalUserDomains
    sqlServer: fabricSqlServer
    sqlDatabase: fabricSqlDatabase
    instances: portalInstances
    integrationSubnetId: network.outputs.portalSubnetId
  }
}

module portalEndpoint 'modules/privateEndpoint.bicep' = if (usePortal) {
  name: 'portal-endpoint'
  params: {
    name: 'pe-${prefix}-portal'
    location: location
    tags: tags
    subnetId: network.outputs.portalEndpointSubnetId
    targetId: portal!.outputs.id
    groupId: 'sites'
    dnsZoneIds: [network.outputs.zoneIds.sites]
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = if (monthlyBudget > 0) {
  name: 'budget-${prefix}'
  properties: {
    category: 'Cost'
    amount: monthlyBudget
    timeGrain: 'Monthly'
    timePeriod: { startDate: budgetStartDate }
    notifications: {
      forecast: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: alertEmails
      }
      actual: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: alertEmails
      }
    }
  }
}

@description('Values for config/environments/<environment>.yaml or the PWC_<ENV>_ settings, without the prefix.')
output settings object = union(
  {
    AZURE_TENANT_ID: tenant().tenantId
    AZURE_SUBSCRIPTION_ID: subscription().subscriptionId
    AZURE_LOCATION: location
    AZURE_RESOURCE_GROUP: resourceGroup().name
    AZURE_WORKSPACE_NAME: workspace.outputs.name
    AZURE_STORAGE_ACCOUNT_NAME: lake.outputs.name
    AZURE_CONTAINER_REGISTRY_NAME: registry.outputs.name
    AZURE_KEY_VAULT_NAME: workspace.outputs.vaultName
    AZURE_APPLICATION_INSIGHTS_NAME: workspace.outputs.insightsName
    AZURE_LOG_ANALYTICS_WORKSPACE_NAME: monitoring.outputs.logAnalyticsWorkspaceName
    AZURE_MANAGED_IDENTITY_RESOURCE_ID: workspaceIdentity.id
    NETWORK_VIRTUAL_NETWORK_RESOURCE_ID: network.outputs.virtualNetworkId
    NETWORK_PRIVATE_ENDPOINT_SUBNET_RESOURCE_ID: network.outputs.endpointSubnetId
    NETWORK_PRIVATE_DNS_ZONE_RESOURCE_IDS: network.outputs.zoneIdList
    AUTOML_COMPUTE_NAME: 'trainer'
    AUTOML_COMPUTE_VM_SIZE: trainerVmSize
    AUTOML_COMPUTE_MAX_INSTANCES: trainerMaxNodes
    AUTOML_DATASET_ACCESS_IDENTITY_RESOURCE_ID: trainer.id
    RETENTION_IMMUTABLE_ARCHIVE_URI: 'https://${archive.outputs.name}.blob.${environment().suffixes.storage}/archive'
    RETENTION_EVALUATOR_STORAGE_URI: 'abfss://truth@${evaluatorStorage.outputs.name}.dfs.${environment().suffixes.storage}'
    WORKFLOWS_OUTPUT_STORAGE_URI: 'abfss://forecasts@${lake.outputs.name}.dfs.${environment().suffixes.storage}'
  },
  useNotifications ? notifications!.outputs.settings : {},
  usePortal ? { NOTIFICATIONS_DASHBOARD_BASE_URL: portal!.outputs.url } : {}
)

@description('DNS records that prove the ownership of the sender domain.')
output emailDomainRecords object = useNotifications ? notifications!.outputs.domainRecords : {}

@description('Needed once, as parameters of shared.bicep.')
output releaseAccess object = {
  trainerPrincipalId: trainer.properties.principalId
  workspacePrincipalId: workspaceIdentity.properties.principalId
}
