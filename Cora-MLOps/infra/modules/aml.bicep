targetScope = 'resourceGroup'

param location string
param tags object
param identityId string
param config {
  name: string
  storageAccountId: string
  keyVaultId: string
  containerRegistryId: string
  applicationInsightsId: string
}

resource workspace 'Microsoft.MachineLearningServices/workspaces@2024-04-01' = {
  name: config.name
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    primaryUserAssignedIdentity: identityId
    storageAccount: config.storageAccountId
    keyVault: config.keyVaultId
    containerRegistry: config.containerRegistryId
    applicationInsights: config.applicationInsightsId
    publicNetworkAccess: 'Disabled'
    managedNetwork: {
      isolationMode: 'AllowOnlyApprovedOutbound'
    }
  }
}

output id string = workspace.id
