param prefix string
param location string
param tags object
param actionGroupId string
param logAnalyticsWorkspaceId string
param workspaceId string
param evaluatorStorageName string

resource failedRuns 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-${prefix}-failed-runs'
  location: 'global'
  tags: tags
  properties: {
    description: 'A training, scoring or release job failed. Fabric keeps the last good forecast.'
    severity: 1
    enabled: true
    scopes: [workspaceId]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    autoMitigate: true
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          name: 'failed'
          criterionType: 'StaticThresholdCriterion'
          metricNamespace: 'Microsoft.MachineLearningServices/workspaces'
          metricName: 'Failed Runs'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Total'
        }
      ]
    }
    actions: [{ actionGroupId: actionGroupId }]
  }
}

resource holdoutDenied 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'alert-${prefix}-holdout-denied'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'Denied access to evaluator storage'
    description: 'An identity without evaluator access tried to read the workbook or holdout truth.'
    severity: 1
    enabled: true
    scopes: [logAnalyticsWorkspaceId]
    evaluationFrequency: 'PT15M'
    windowSize: 'PT15M'
    // The table appears only after the first storage log arrives.
    skipQueryValidation: true
    criteria: {
      allOf: [
        {
          query: 'StorageBlobLogs | where AccountName == "${evaluatorStorageName}" | where toint(StatusCode) in (401, 403) | where isnotempty(RequesterObjectId) or StatusText != "NoAuthenticationInformation"'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: [actionGroupId] }
  }
}
