// Free alert rules for ChaosComposer: platform metric, Activity Log, Service Health and Resource Health.
// Azure includes 10 monitored metric time series per month. The rules below use 8.
// Every dimension names exactly one value, so a rule cannot grow into more time series.
// Do not add log search alerts, dynamic thresholds, wildcards or web tests here: they are billed.
param enabled bool = true

@description('Optional action groups. Empty means that alerts appear only in Azure Monitor.')
param actionGroupIds array = []

param functionAppName string = 'func-groupt-chaoscomposer-dev'
param appInsightsName string = functionAppName
param cosmosAccountName string = 'cosmos-groupt-chaoscomposer-dev'
param signalrName string = 'signalr-groupt-chaoscomposer-dev'
param openAIName string = 'aoai-chaoscomposer-dev'

@description('Regions whose service incidents matter. Global covers services such as Microsoft Entra ID.')
param serviceHealthRegions array = ['Germany West Central', 'Sweden Central', 'Global']

var functionAppId = resourceId('Microsoft.Web/sites', functionAppName)
var appInsightsId = resourceId('Microsoft.Insights/components', appInsightsName)

var metricAlerts = [
  {
    name: 'chaoscomposer-api-unhandled-errors'
    description: 'The API returned HTTP 500 at least 5 times in 15 minutes.'
    severity: 1
    resourceId: appInsightsId
    conditions: [
      {
        namespace: 'Microsoft.Insights/components'
        metric: 'requests/count'
        aggregation: 'Count'
        operator: 'GreaterThanOrEqual'
        threshold: 5
        dimensions: [{ name: 'request/resultCode', operator: 'Include', values: ['500'] }]
      }
    ]
  }
  {
    name: 'chaoscomposer-api-dependency-errors'
    description: 'The API returned HTTP 503 at least 5 times in 15 minutes. The usual cause is unavailable game storage.'
    severity: 1
    resourceId: appInsightsId
    conditions: [
      {
        namespace: 'Microsoft.Insights/components'
        metric: 'requests/count'
        aggregation: 'Count'
        operator: 'GreaterThanOrEqual'
        threshold: 5
        dimensions: [{ name: 'request/resultCode', operator: 'Include', values: ['503'] }]
      }
    ]
  }
  {
    name: 'chaoscomposer-api-latency'
    description: 'At least 20 successful responses in 15 minutes took more than 1 second on average.'
    severity: 2
    resourceId: appInsightsId
    conditions: [
      {
        namespace: 'Microsoft.Insights/components'
        metric: 'requests/duration'
        aggregation: 'Average'
        operator: 'GreaterThan'
        threshold: 1000
        dimensions: [{ name: 'request/resultCode', operator: 'Include', values: ['200'] }]
      }
      {
        namespace: 'Microsoft.Insights/components'
        metric: 'requests/count'
        aggregation: 'Count'
        operator: 'GreaterThanOrEqual'
        threshold: 20
        dimensions: [{ name: 'request/resultCode', operator: 'Include', values: ['200'] }]
      }
    ]
  }
  {
    name: 'chaoscomposer-functions-stopped'
    description: 'Fewer than 30 function executions in 15 minutes. The game timer alone should run 60 times.'
    severity: 1
    resourceId: functionAppId
    conditions: [
      {
        namespace: 'Microsoft.Web/sites'
        metric: 'OnDemandFunctionExecutionCount'
        aggregation: 'Total'
        operator: 'LessThan'
        threshold: 30
        dimensions: []
      }
    ]
  }
  {
    name: 'chaoscomposer-cosmos-throttling'
    description: 'Cosmos DB rejected more than 10 requests with status 429 in 15 minutes.'
    severity: 2
    resourceId: resourceId('Microsoft.DocumentDB/databaseAccounts', cosmosAccountName)
    conditions: [
      {
        namespace: 'Microsoft.DocumentDB/databaseAccounts'
        metric: 'TotalRequests'
        aggregation: 'Count'
        operator: 'GreaterThan'
        threshold: 10
        dimensions: [{ name: 'StatusCode', operator: 'Include', values: ['429'] }]
      }
    ]
  }
  {
    name: 'chaoscomposer-openai-rate-limited'
    description: 'Azure OpenAI rejected at least 3 requests with status 429 in 15 minutes.'
    severity: 2
    resourceId: resourceId('Microsoft.CognitiveServices/accounts', openAIName)
    conditions: [
      {
        namespace: 'Microsoft.CognitiveServices/accounts'
        metric: 'AzureOpenAIRequests'
        aggregation: 'Total'
        operator: 'GreaterThanOrEqual'
        threshold: 3
        dimensions: [{ name: 'StatusCode', operator: 'Include', values: ['429'] }]
      }
    ]
  }
  {
    name: 'chaoscomposer-signalr-connections'
    description: 'SignalR used at least 80% of its connection quota (16 of 20 on the Free tier).'
    severity: 2
    resourceId: resourceId('Microsoft.SignalRService/SignalR', signalrName)
    conditions: [
      {
        namespace: 'Microsoft.SignalRService/SignalR'
        metric: 'ConnectionQuotaUtilization'
        aggregation: 'Maximum'
        operator: 'GreaterThanOrEqual'
        threshold: 80
        dimensions: []
      }
    ]
  }
]

// Conditions use the Activity Log field names. The rules have no charge and no time series.
var succeeded = { field: 'status', equals: 'Succeeded' }
var activityAlerts = [
  {
    name: 'chaoscomposer-function-app-changed'
    description: 'The Function App was stopped or its configuration was changed.'
    scope: functionAppId
    conditions: [
      { field: 'category', equals: 'Administrative' }
      succeeded
      {
        anyOf: [
          { field: 'operationName', equals: 'Microsoft.Web/sites/stop/action' }
          { field: 'operationName', equals: 'Microsoft.Web/sites/config/write' }
        ]
      }
    ]
  }
  {
    name: 'chaoscomposer-resource-deleted'
    description: 'A project resource or role assignment was deleted.'
    scope: resourceGroup().id
    conditions: [
      { field: 'category', equals: 'Administrative' }
      succeeded
      {
        anyOf: [
          { field: 'operationName', equals: 'Microsoft.Web/sites/delete' }
          { field: 'operationName', equals: 'Microsoft.DocumentDB/databaseAccounts/delete' }
          { field: 'operationName', equals: 'Microsoft.SignalRService/SignalR/delete' }
          { field: 'operationName', equals: 'Microsoft.Storage/storageAccounts/delete' }
          { field: 'operationName', equals: 'Microsoft.CognitiveServices/accounts/delete' }
          { field: 'operationName', equals: 'Microsoft.Authorization/roleAssignments/delete' }
        ]
      }
    ]
  }
  {
    name: 'chaoscomposer-deployment-failed'
    description: 'An infrastructure deployment to the project resource group failed.'
    scope: resourceGroup().id
    conditions: [
      { field: 'category', equals: 'Administrative' }
      { field: 'operationName', equals: 'Microsoft.Resources/deployments/write' }
      { field: 'status', equals: 'Failed' }
    ]
  }
  {
    name: 'chaoscomposer-service-health'
    description: 'Azure reported an incident, maintenance or required action in a region the project uses.'
    scope: subscription().id
    conditions: [
      { field: 'category', equals: 'ServiceHealth' }
      {
        anyOf: [
          { field: 'properties.incidentType', equals: 'Incident' }
          { field: 'properties.incidentType', equals: 'Maintenance' }
          { field: 'properties.incidentType', equals: 'ActionRequired' }
        ]
      }
      { field: 'properties.impactedServices[*].ImpactedRegions[*].RegionName', containsAny: serviceHealthRegions }
    ]
  }
  {
    name: 'chaoscomposer-resource-health'
    description: 'Azure reported a project resource as unavailable or degraded for a reason other than a user action.'
    scope: resourceGroup().id
    conditions: [
      { field: 'category', equals: 'ResourceHealth' }
      {
        anyOf: [
          { field: 'properties.currentHealthStatus', equals: 'Unavailable' }
          { field: 'properties.currentHealthStatus', equals: 'Degraded' }
        ]
      }
      {
        anyOf: [
          { field: 'properties.cause', equals: 'PlatformInitiated' }
          { field: 'properties.cause', equals: 'Unknown' }
        ]
      }
    ]
  }
]

resource metricAlertRules 'Microsoft.Insights/metricAlerts@2018-03-01' = [
  for alert in metricAlerts: {
    name: alert.name
    location: 'global'
    properties: {
      description: alert.description
      severity: alert.severity
      enabled: enabled
      scopes: [alert.resourceId]
      evaluationFrequency: 'PT5M'
      windowSize: 'PT15M'
      autoMitigate: true
      criteria: {
        'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
        allOf: [
          for (condition, index) in alert.conditions: {
            name: 'condition${index}'
            criterionType: 'StaticThresholdCriterion'
            metricNamespace: condition.namespace
            metricName: condition.metric
            timeAggregation: condition.aggregation
            operator: condition.operator
            threshold: condition.threshold
            dimensions: condition.dimensions
          }
        ]
      }
      actions: [for id in actionGroupIds: { actionGroupId: id }]
    }
  }
]

resource activityAlertRules 'Microsoft.Insights/activityLogAlerts@2020-10-01' = [
  for alert in activityAlerts: {
    name: alert.name
    location: 'Global'
    properties: {
      description: alert.description
      enabled: enabled
      scopes: [alert.scope]
      condition: { allOf: alert.conditions }
      actions: { actionGroups: [for id in actionGroupIds: { actionGroupId: id }] }
    }
  }
]
