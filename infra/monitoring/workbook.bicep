// Azure Monitor Workbook for ChaosComposer. References existing resources and creates only the workbook.
// The subscription policy allows only certain regions. The resource group's own region is not one of them.
param location string = 'germanywestcentral'
param workbookName string = 'ChaosComposer operations'
param functionAppName string = 'func-groupt-chaoscomposer-dev'
param appInsightsName string = functionAppName
param cosmosAccountName string = 'cosmos-groupt-chaoscomposer-dev'
param signalrName string = 'signalr-groupt-chaoscomposer-dev'
param storageAccountName string = 'rggrouptchaoscomposa3b8'
param openAIName string = 'aoai-chaoscomposer-dev'

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

var resourceIds = {
  __APP_INSIGHTS_ID__: appInsights.id
  __FUNCTION_APP_ID__: resourceId('Microsoft.Web/sites', functionAppName)
  __COSMOS_ID__: resourceId('Microsoft.DocumentDB/databaseAccounts', cosmosAccountName)
  __SIGNALR_ID__: resourceId('Microsoft.SignalRService/SignalR', signalrName)
  __STORAGE_ID__: resourceId('Microsoft.Storage/storageAccounts', storageAccountName)
  __SUBSCRIPTION_ID__: subscription().id
  __RESOURCE_GROUP_ID__: resourceGroup().id
  __OPENAI_ID__: resourceId('Microsoft.CognitiveServices/accounts', openAIName)
}

resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(resourceGroup().id, 'chaoscomposer-operations')
  location: location
  kind: 'shared'
  properties: {
    displayName: workbookName
    category: 'workbook'
    sourceId: appInsights.id
    serializedData: reduce(
      items(resourceIds),
      loadTextContent('workbook.json'),
      (content, entry) => replace(string(content), entry.key, entry.value)
    )
  }
}

output workbookId string = workbook.id
