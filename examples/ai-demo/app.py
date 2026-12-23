# Synthetic unresolved client for the assisted review workflow.
def handler(event, context):
    return context.storage.put_item(Item=event)
