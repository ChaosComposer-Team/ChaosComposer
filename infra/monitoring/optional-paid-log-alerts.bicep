// OPTIONAL AND PAID. Four log search alerts, about $0.50 each per month at a 15-minute frequency.
// Not deployed. free-alerts.bicep covers similar conditions at no charge; see docs/monitoring.md.

@description('Must be set to true explicitly, so that no default command can create billable rules.')
@allowed([true])
param acceptMonthlyCharges bool

// The subscription policy allows only certain regions. The resource group's own region is not one of them.
param location string = 'germanywestcentral'
param enabled bool = true
param actionGroupIds array = []
param appInsightsName string = 'func-groupt-chaoscomposer-dev'

// Each query returns one row when its threshold is breached and no rows otherwise.
var logAlerts = [
  {
    name: 'chaoscomposer-log-api-server-errors'
    description: 'At least 5 and at least 5% of API responses were 5xx in 15 minutes.'
    severity: 1
    query: loadTextContent('optional-paid-log-alerts/api_server_errors.kql')
  }
  {
    name: 'chaoscomposer-log-api-latency'
    description: 'API p95 latency exceeded 2 seconds over at least 20 requests in 15 minutes, excluding AI requests.'
    severity: 2
    query: loadTextContent('optional-paid-log-alerts/api_latency.kql')
  }
  {
    name: 'chaoscomposer-log-game-timer-stopped'
    description: 'The game deadline timer succeeded fewer than 30 times in 15 minutes. 60 runs are expected.'
    severity: 1
    query: loadTextContent('optional-paid-log-alerts/game_timer_stopped.kql')
  }
  {
    name: 'chaoscomposer-log-ai-failures'
    description: 'At least 3 and at least 20% of AI requests failed in 15 minutes.'
    severity: 2
    query: loadTextContent('optional-paid-log-alerts/ai_failures.kql')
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
      enabled: enabled && acceptMonthlyCharges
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
