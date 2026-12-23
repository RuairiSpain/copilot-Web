@description('The dashboards: a private web app that signs in with Entra ID and holds no secret.')
param prefix string
param name string
param location string
param tags object
param environmentName string
param logAnalyticsWorkspaceId string
param actionGroupId string
param identityId string
param identityClientId string
param registryName string

@description('Digest of the pwc-kpi-portal image: 64 hex digits, as the image workflow reports it.')
@minLength(64)
@maxLength(64)
param imageDigest string

@description('Client ID of the Entra application that people sign in to.')
param signInClientId string
param recipientDomains string[]
param sqlServer string
param sqlDatabase string

@minValue(1)
param instances int
param integrationSubnetId string

var url = 'https://${name}.azurewebsites.net'
var settings = {
  AZURE_CLIENT_ID: identityClientId
  KPI_ENVIRONMENT: environmentName
  KPI_PORTAL_URL: url
  KPI_RECIPIENT_DOMAINS: string(recipientDomains)
  KPI_SQL_DATABASE: sqlDatabase
  KPI_SQL_SERVER: sqlServer
  KPI_TENANT_ID: tenant().tenantId
  // App Service signs in to Entra ID with the managed identity instead of a secret.
  OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID: identityClientId
  WEBSITES_ENABLE_APP_SERVICE_STORAGE: 'false'
  WEBSITES_PORT: '8080'
}

resource plan 'Microsoft.Web/serverfarms@2024-11-01' = {
  name: 'asp-${prefix}-portal'
  location: location
  tags: tags
  kind: 'linux'
  sku: { name: 'P0v3', tier: 'Premium0V3', capacity: instances }
  properties: { reserved: true, zoneRedundant: instances > 1 }
}

resource site 'Microsoft.Web/sites@2024-11-01' = {
  name: name
  location: location
  tags: tags
  kind: 'app,linux,container'
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    publicNetworkAccess: 'Disabled'
    clientAffinityEnabled: false
    sshEnabled: false
    virtualNetworkSubnetId: integrationSubnetId
    outboundVnetRouting: { allTraffic: true }
    siteConfig: {
      linuxFxVersion: 'DOCKER|${registryName}${environment().suffixes.acrLoginServer}/pwc-kpi-portal@sha256:${imageDigest}'
      acrUseManagedIdentityCreds: true
      acrUserManagedIdentityID: identityClientId
      alwaysOn: true
      ftpsState: 'Disabled'
      healthCheckPath: '/healthz'
      http20Enabled: true
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      remoteDebuggingEnabled: false
      appSettings: [for item in items(settings): { name: item.key, value: item.value }]
    }
  }
}

resource ftpPassword 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-11-01' = {
  parent: site
  name: 'ftp'
  properties: { allow: false }
}

resource deployPassword 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-11-01' = {
  parent: site
  name: 'scm'
  properties: { allow: false }
}

resource signIn 'Microsoft.Web/sites/config@2024-11-01' = {
  parent: site
  name: 'authsettingsV2'
  properties: {
    platform: { enabled: true, runtimeVersion: '~1' }
    globalValidation: {
      requireAuthentication: true
      unauthenticatedClientAction: 'RedirectToLoginPage'
      redirectToProvider: 'azureactivedirectory'
      excludedPaths: ['/healthz']
    }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          clientId: signInClientId
          clientSecretSettingName: 'OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID'
          openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0'
        }
        validation: {
          allowedAudiences: [signInClientId]
          defaultAuthorizationPolicy: { allowedApplications: [signInClientId] }
        }
      }
    }
    login: {
      tokenStore: { enabled: false }
      preserveUrlFragmentsForLogins: true
      cookieExpiration: { convention: 'FixedTime', timeToExpiration: '08:00:00' }
      nonce: { validateNonce: true }
    }
    httpSettings: { requireHttps: true }
  }
}

resource logs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: site
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [
      for category in [
        'AppServiceHTTPLogs'
        'AppServiceConsoleLogs'
        'AppServicePlatformLogs'
        'AppServiceAuditLogs'
        'AppServiceIPSecAuditLogs'
        'AppServiceAuthenticationLogs'
      ]: { category: category, enabled: true }
    ]
  }
}

resource unhealthy 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-${prefix}-portal-unhealthy'
  location: 'global'
  tags: tags
  properties: {
    description: 'The dashboards do not answer their health check.'
    severity: 2
    enabled: true
    scopes: [site.id]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    autoMitigate: true
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'health'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'Microsoft.Web/sites'
          metricName: 'HealthCheckStatus'
          operator: 'LessThan'
          threshold: 100
          timeAggregation: 'Average'
        }
      ]
    }
    actions: [{ actionGroupId: actionGroupId }]
  }
}

resource errors 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-${prefix}-portal-errors'
  location: 'global'
  tags: tags
  properties: {
    description: 'The dashboards return server errors, for example because the Fabric database refuses access.'
    severity: 2
    enabled: true
    scopes: [site.id]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    autoMitigate: true
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'errors'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'Microsoft.Web/sites'
          metricName: 'Http5xx'
          operator: 'GreaterThan'
          threshold: 5
          timeAggregation: 'Total'
        }
      ]
    }
    actions: [{ actionGroupId: actionGroupId }]
  }
}

output id string = site.id
output url string = url
