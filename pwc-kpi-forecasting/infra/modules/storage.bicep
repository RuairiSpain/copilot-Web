import { roles } from 'roles.bicep'

@description('Globally unique account name.')
param name string
param location string
param tags object
param containers string[]
param hierarchicalNamespace bool = true

@description('Files are needed only by the Azure ML workspace account.')
param fileShares bool = false

@description('0 keeps the account mutable. Otherwise every new blob is locked for this many days.')
@minValue(0)
@maxValue(146000)
param immutabilityDays int = 0

@description('Locking is irreversible: the period can then only be extended.')
param lockImmutability bool = false

@minValue(7)
@maxValue(365)
param softDeleteDays int
param sku string
param logAnalyticsWorkspaceId string

@description('Fabric workspaces allowed through the firewall with their workspace identity.')
param fabricWorkspaceIds string[] = []

@description('Key URI and identity for customer-managed encryption; empty uses Microsoft-managed keys.')
param encryptionKeyUri string = ''
param encryptionIdentityId string = ''

@description('Container-level data access: principal ID, container and role name.')
param access { principalId: string, container: string, role: 'blobReader' | 'blobContributor' }[] = []

@description('Account-level access, for workspace identities and the workspace default account.')
param accountAccess {
  principalId: string
  role: 'blobContributor' | 'blobDelegator' | 'fileContributor' | 'contributor' | 'networkConnectionApprover'
}[] = []

var immutable = immutabilityDays > 0
var customerKey = !empty(encryptionKeyUri)

resource account 'Microsoft.Storage/storageAccounts@2024-01-01' = {
  name: name
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: sku }
  identity: customerKey
    ? { type: 'UserAssigned', userAssignedIdentities: { '${encryptionIdentityId}': {} } }
    : { type: 'None' }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowCrossTenantReplication: false
    allowSharedKeyAccess: false
    allowedCopyScope: 'AAD'
    defaultToOAuthAuthentication: true
    isHnsEnabled: hierarchicalNamespace
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Disabled'
    supportsHttpsTrafficOnly: true
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'None'
      // Trusted workspace access: Fabric has no private endpoint of its own to present.
      resourceAccessRules: [
        for id in fabricWorkspaceIds: {
          tenantId: tenant().tenantId
          resourceId: '/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/Fabric/providers/Microsoft.Fabric/workspaces/${id}'
        }
      ]
    }
    encryption: {
      requireInfrastructureEncryption: true
      keySource: customerKey ? 'Microsoft.Keyvault' : 'Microsoft.Storage'
      identity: customerKey ? { userAssignedIdentity: encryptionIdentityId } : null
      keyvaultproperties: customerKey
        ? {
            keyname: split(encryptionKeyUri, '/')[4]
            keyvaulturi: join(take(split(encryptionKeyUri, '/'), 3), '/')
          }
        : null
      services: {
        blob: { enabled: true, keyType: 'Account' }
        file: { enabled: true, keyType: 'Account' }
      }
    }
    immutableStorageWithVersioning: immutable
      ? {
          enabled: true
          immutabilityPolicy: {
            allowProtectedAppendWrites: false
            immutabilityPeriodSinceCreationInDays: max(immutabilityDays, 1)
            state: lockImmutability ? 'Locked' : 'Unlocked'
          }
        }
      : null
  }
}

resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2024-01-01' = {
  parent: account
  name: 'default'
  properties: {
    // Versioning is not available with a hierarchical namespace.
    isVersioningEnabled: !hierarchicalNamespace
    deleteRetentionPolicy: { enabled: true, days: softDeleteDays }
    containerDeleteRetentionPolicy: { enabled: true, days: softDeleteDays }
  }
}

resource container 'Microsoft.Storage/storageAccounts/blobServices/containers@2024-01-01' = [
  for item in containers: {
    parent: blobs
    name: item
    properties: { publicAccess: 'None' }
  }
]

resource files 'Microsoft.Storage/storageAccounts/fileServices@2024-01-01' = if (fileShares) {
  parent: account
  name: 'default'
  properties: { shareDeleteRetentionPolicy: { enabled: true, days: softDeleteDays } }
}

resource blobLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: blobs
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [for category in ['StorageRead', 'StorageWrite', 'StorageDelete']: { category: category, enabled: true }]
  }
}

resource dataAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for item in access: {
    name: guid(account.id, item.container, item.principalId, item.role)
    scope: container[indexOf(containers, item.container)]
    properties: {
      principalId: item.principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles[item.role])
    }
  }
]

resource accountRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for item in accountAccess: {
    name: guid(account.id, item.principalId, item.role)
    scope: account
    properties: {
      principalId: item.principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles[item.role])
    }
  }
]

output id string = account.id
output name string = account.name
