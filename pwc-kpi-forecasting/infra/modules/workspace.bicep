import { roles } from 'roles.bicep'

@description('An Azure ML workspace with its own vault, default storage, network and clusters.')
param prefix string
param name string
param vaultName string
param storageName string
param location string
param tags object
param storageSku string
param softDeleteDays int
param encryptionKeyUri string
param encryptionIdentityId string
param identityId string
param identityPrincipalId string
param registryId string
param logAnalyticsWorkspaceId string

@description('GitHub, Fabric or people who submit jobs. They can use every cluster in this workspace.')
param jobSubmitters string[]
param clusters { name: string, vmSize: string, maxNodes: int, identityId: string, principalId: string }[]
param datastores { name: string, account: string, container: string, hierarchicalNamespace: bool }[]

@description('Accounts reached from jobs through a managed private endpoint.')
param privateTargets { name: string, id: string, group: 'blob' | 'dfs' }[]
param subnetId string
param zoneIds object

var storageId = resourceId('Microsoft.Storage/storageAccounts', storageName)

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${prefix}'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalyticsWorkspaceId
    DisableIpMasking: false
  }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: vaultName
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
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
  }
}

module storage 'storage.bicep' = {
  name: '${prefix}-default-storage'
  params: {
    name: storageName
    location: location
    tags: tags
    containers: []
    hierarchicalNamespace: false
    fileShares: true
    softDeleteDays: softDeleteDays
    sku: storageSku
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    encryptionKeyUri: encryptionKeyUri
    encryptionIdentityId: encryptionIdentityId
    accountAccess: concat(
      map(['contributor', 'blobContributor', 'fileContributor', 'networkConnectionApprover'], role => {
        principalId: identityPrincipalId
        role: role
      }),
      map(clusters, cluster => { principalId: cluster.principalId, role: 'blobContributor' })
    )
  }
}

resource vaultRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for role in ['contributor', 'keyVaultAdministrator', 'networkConnectionApprover']: {
    name: guid(vault.id, identityPrincipalId, role)
    scope: vault
    properties: {
      principalId: identityPrincipalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles[role])
    }
  }
]

resource insightsRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(insights.id, identityPrincipalId, 'contributor')
  scope: insights
  properties: {
    principalId: identityPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.contributor)
  }
}

resource workspace 'Microsoft.MachineLearningServices/workspaces@2026-03-01' = {
  name: name
  location: location
  tags: tags
  kind: 'Default'
  sku: { name: 'Basic', tier: 'Basic' }
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    friendlyName: name
    storageAccount: storage.outputs.id
    keyVault: vault.id
    applicationInsights: insights.id
    containerRegistry: registryId
    primaryUserAssignedIdentity: identityId
    publicNetworkAccess: 'Disabled'
    systemDatastoresAuthMode: 'identity'
    v1LegacyMode: false
    provisionNetworkNow: true
    managedNetwork: {
      // Azure adds the required service tags and the endpoints of the linked resources.
      isolationMode: 'AllowOnlyApprovedOutbound'
      outboundRules: toObject(privateTargets, target => target.name, target => {
        type: 'PrivateEndpoint'
        category: 'UserDefined'
        destination: { serviceResourceId: target.id, subresourceTarget: target.group, sparkEnabled: false }
      })
    }
  }
  dependsOn: [vaultRoles, insightsRole]
}

resource compute 'Microsoft.MachineLearningServices/workspaces/computes@2026-03-01' = [
  for cluster in clusters: {
    parent: workspace
    name: cluster.name
    location: location
    tags: tags
    identity: { type: 'UserAssigned', userAssignedIdentities: { '${cluster.identityId}': {} } }
    properties: {
      computeType: 'AmlCompute'
      disableLocalAuth: true
      properties: {
        vmSize: cluster.vmSize
        vmPriority: 'Dedicated'
        osType: 'Linux'
        enableNodePublicIp: false
        remoteLoginPortPublicAccess: 'Disabled'
        scaleSettings: { minNodeCount: 0, maxNodeCount: cluster.maxNodes, nodeIdleTimeBeforeScaleDown: 'PT5M' }
      }
    }
  }
]

@batchSize(1)
resource stores 'Microsoft.MachineLearningServices/workspaces/datastores@2026-03-01' = [
  for store in datastores: {
    parent: workspace
    name: store.name
    properties: union(
      {
        accountName: store.account
        // No stored credential: every read uses the identity of the job.
        credentials: { credentialsType: 'None' }
      },
      store.hierarchicalNamespace
        ? { datastoreType: 'AzureDataLakeGen2', filesystem: store.container }
        : { datastoreType: 'AzureBlob', containerName: store.container }
    )
  }
]

resource submitters 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in jobSubmitters: {
    name: guid(workspace.id, principalId, 'mlDataScientist')
    scope: workspace
    properties: {
      principalId: principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.mlDataScientist)
    }
  }
]

resource workspaceLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: workspace
  properties: { workspaceId: logAnalyticsWorkspaceId, logs: [{ categoryGroup: 'allLogs', enabled: true }] }
}

resource vaultLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: vault
  properties: { workspaceId: logAnalyticsWorkspaceId, logs: [{ categoryGroup: 'audit', enabled: true }] }
}

module endpoints 'privateEndpoint.bicep' = [
  for item in [
    { group: 'amlworkspace', target: workspace.id, zones: [zoneIds.api, zoneIds.notebooks] }
    { group: 'vault', target: vault.id, zones: [zoneIds.vault] }
    { group: 'blob', target: storageId, zones: [zoneIds.blob] }
    { group: 'file', target: storageId, zones: [zoneIds.file] }
  ]: {
    name: '${prefix}-pe-${item.group}'
    params: {
      name: 'pe-${prefix}-${item.group}'
      location: location
      tags: tags
      subnetId: subnetId
      targetId: item.target
      groupId: item.group
      dnsZoneIds: item.zones
    }
  }
]

output id string = workspace.id
output name string = workspace.name
output vaultName string = vault.name
output insightsName string = insights.name
