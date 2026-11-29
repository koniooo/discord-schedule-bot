#!/usr/bin/env bash
# Build the Lambda ZIP and upload it to the discord-schedule-bot function.
#
# Needs AWS credentials (e.g. `aws login`) and the project's virtual
# environment active:
#   bash scripts/deploy_lambda.sh
# Every aws command prints only chosen fields: the full function
# configuration includes the env vars, and with them the bot token.
set -o errexit -o nounset -o pipefail
cd "$(dirname "$0")/.."

function_name=discord-schedule-bot

bash scripts/build_lambda_zip.sh

aws lambda update-function-code \
    --function-name "$function_name" \
    --zip-file fileb://build/lambda.zip \
    --query 'LastUpdateStatus'

aws lambda wait function-updated \
    --function-name "$function_name"

aws lambda get-function-configuration \
    --function-name "$function_name" \
    --query '{
        FunctionName: FunctionName,
        State: State,
        LastUpdateStatus: LastUpdateStatus,
        LastModified: LastModified,
        CodeSize: CodeSize,
        CodeSha256: CodeSha256,
        Runtime: Runtime,
        Handler: Handler
    }'
