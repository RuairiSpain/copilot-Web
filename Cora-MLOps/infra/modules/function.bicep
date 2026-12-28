targetScope = 'resourceGroup'

param location string
param tags object
param identityId string
param identityClientId string
param config {
  planName: string
  appName: string
  premiumSku: 'EP1' | 'EP2' | 'EP3'
  pythonVersion: string
  integrationSubnetId: string
  hostStorageAccountName: string
  contentShareName: string
  contentShareSecretUri: string
}

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: config.planName
  location: location
  tags: tags
  kind: 'elastic'
  sku: {
    name: config.premiumSku
    tier: 'ElasticPremium'
    family: 'EP'
  }
  properties: {
    reserved: true
  }
}

resource app 'Microsoft.Web/sites@2023-12-01' = {
  name: config.appName
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    serverFarmId: plan.id
    reserved: true
    enabled: false
    httpsOnly: true
    publicNetworkAccess: 'Disabled'
    virtualNetworkSubnetId: config.integrationSubnetId
    vnetRouteAllEnabled: true
    vnetContentShareEnabled: true
    keyVaultReferenceIdentity: identityId
    siteConfig: {
      linuxFxVersion: 'Python|${config.pythonVersion}'
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      appSettings: [
        {
          name: 'FUNCTIONS_EXTENSION_VERSION'
          value: '~4'
        }
        {
          name: 'FUNCTIONS_WORKER_RUNTIME'
          value: 'python'
        }
        {
          name: 'AzureWebJobsStorage__accountName'
          value: config.hostStorageAccountName
        }
        {
          name: 'AzureWebJobsStorage__credential'
          value: 'managedidentity'
        }
        {
          name: 'AzureWebJobsStorage__clientId'
          value: identityClientId
        }
        {
          name: 'WEBSITE_CONTENTSHARE'
          value: config.contentShareName
        }
        {
          name: 'WEBSITE_CONTENTAZUREFILECONNECTIONSTRING'
          value: '@Microsoft.KeyVault(SecretUri=${config.contentShareSecretUri})'
        }
        {
          name: 'WEBSITE_SKIP_CONTENTSHARE_VALIDATION'
          value: '1'
        }
      ]
    }
  }
}

output id string = app.id
