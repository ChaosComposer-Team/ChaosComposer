// Alert rules for ChaosComposer. Deploying this file creates billable resources; see docs/monitoring.md.
// No one is notified unless actionGroupIds is supplied. Alerts still appear in Azure Monitor.
// The subscription policy allows only certain regions. The resource group's own region is not one of them.
param location string = 'germanywestcentral'
param enabled bool = true
param actionGroupIds array = []
param appInsightsName string = 'func-groupt-chaoscomposer-dev'
param cosmosAccountName string = 'cosmos-groupt-chaoscomposer-dev'
param signalrName string = 'signalr-groupt-chaoscomposer-dev'
param openAIName string = 'aoai-chaoscomposer-dev'

// Each query returns one row when its threshold is breached and no rows otherwise.
var logAlerts = [
  {
    name: 'chaoscomposer-api-server-errors'
    description: 'At least 5 and at least 5% of API responses were 5xx in 15 minutes.'
    severity: 1
    query: loadTextContent('alerts/api_server_errors.kql')
  }
  {
    name: 'chaoscomposer-api-latency'
    description: 'API p95 latency exceeded 2 seconds over at least 20 requests in 15 minutes, excluding AI requests.'
    severity: 2
    query: loadTextContent('alerts/api_latency.kql')
  }
  {
    name: 'chaoscomposer-game-timer-stopped'
    description: 'The game deadline timer succeeded fewer than 30 times in 15 minutes. 60 runs are expected.'
    severity: 1
    query: loadTextContent('alerts/game_timer_stopped.kql')
  }
  {
    name: 'chaoscomposer-ai-failures'
    description: 'At least 3 and at least 20% of AI requests failed in 15 minutes.'
    severity: 2
    query: loadTextContent('alerts/ai_failures.kql')
  }
]

var metricAlerts = [
  {
    name: 'chaoscomposer-cosmos-throttling'
    description: 'Cosmos DB rejected more than 10 requests with status 429 in 15 minutes.'
    resourceId: resourceId('Microsoft.DocumentDB/databaseAccounts', cosmosAccountName)
    namespace: 'Microsoft.DocumentDB/databaseAccounts'
    metric: 'TotalRequests'
    aggregation: 'Count'
    operator: 'GreaterThan'
    threshold: 10
    dimensions: [{ name: 'StatusCode', operator: 'Include', values: ['429'] }]
  }
  {
    name: 'chaoscomposer-openai-rate-limited'
    description: 'Azure OpenAI rejected at least 3 requests with status 429 in 15 minutes.'
    resourceId: resourceId('Microsoft.CognitiveServices/accounts', openAIName)
    namespace: 'Microsoft.CognitiveServices/accounts'
    metric: 'AzureOpenAIRequests'
    aggregation: 'Total'
    operator: 'GreaterThanOrEqual'
    threshold: 3
    dimensions: [{ name: 'StatusCode', operator: 'Include', values: ['429'] }]
  }
  {
    name: 'chaoscomposer-signalr-connections'
    description: 'SignalR used at least 80% of its connection quota (16 of 20 on the Free tier).'
    resourceId: resourceId('Microsoft.SignalRService/SignalR', signalrName)
    namespace: 'Microsoft.SignalRService/SignalR'
    metric: 'ConnectionQuotaUtilization'
    aggregation: 'Maximum'
    operator: 'GreaterThanOrEqual'
    threshold: 80
    dimensions: []
  }
]

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

resource logAlertRules 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = [
  for alert in logAlerts: {
    name: alert.name
    location: location
    kind: 'LogAlert'
    properties: {
      displayName: alert.name
      description: alert.description
      severity: alert.severity
      enabled: enabled
      scopes: [appInsights.id]
      evaluationFrequency: 'PT15M'
      windowSize: 'PT15M'
      autoMitigate: true
      criteria: {
        allOf: [
          {
            query: alert.query
            timeAggregation: 'Count'
            operator: 'GreaterThan'
            threshold: 0
            failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
          }
        ]
      }
      actions: { actionGroups: actionGroupIds }
    }
  }
]

resource metricAlertRules 'Microsoft.Insights/metricAlerts@2018-03-01' = [
  for alert in metricAlerts: {
    name: alert.name
    location: 'global'
    properties: {
      description: alert.description
      severity: 2
      enabled: enabled
      scopes: [alert.resourceId]
      evaluationFrequency: 'PT5M'
      windowSize: 'PT15M'
      autoMitigate: true
      criteria: {
        'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
        allOf: [
          {
            name: 'threshold'
            criterionType: 'StaticThresholdCriterion'
            metricNamespace: alert.namespace
            metricName: alert.metric
            timeAggregation: alert.aggregation
            operator: alert.operator
            threshold: alert.threshold
            dimensions: alert.dimensions
          }
        ]
      }
      actions: [for id in actionGroupIds: { actionGroupId: id }]
    }
  }
]
