# Deploy the CTET app to AWS

The `abhyas-ctet-live` stack runs in `ap-southeast-2` using the `ctet` profile.
The student site is [Abhyas CTET](https://d1obvtaf3jr4mc.cloudfront.net).
Live verification covered signed-out access, Cognito sign-in, a completed
150-question mock, saved marks and isolation between two temporary accounts.
The test accounts were removed. Email delivery can be checked by registering
with an inbox you control.

Creating this stack and invoking its services can consume AWS credits. How long
the app can run depends on traffic, model use, other AWS resources and the
credit expiry date.

The base deployment uses on-demand Bedrock and creates no database cluster.
Activity rewards are one-time credits. Follow the tasks shown in Explore AWS
and verify their completion in the console.

## What is deployed

| Part | Service | Data |
| --- | --- | --- |
| Website | Private S3 bucket through CloudFront | Public HTML, JavaScript and CSS only |
| API | API Gateway HTTP API and Lambda | Validates requests and signed-in students |
| Student identity | Cognito user pool, Lite tier | Verified email and authentication |
| Student history | DynamoDB Standard, provisioned 5 read/5 write units | User-scoped attempts, answers, marks and jobs |
| Large records | Private S3 assets bucket | Immutable question sets and attempt question snapshots |
| Retrieval | Read-only SQLite FTS5 snapshot from S3 | PDF excerpts and source metadata, without user records |
| Related Reading | Verified chapter index and private S3 files | Authenticated chapter recommendations, exact chapter PDFs and extracted text |
| Optional reading cache | Aurora PostgreSQL Express | Shared chapter matches keyed by hashes, with no student records |
| Generation | SQS and a Lambda worker | Resumable generation/review stages |
| Foundation model | Bedrock Converse | Amazon Nova Lite v1 or Nova Pro v1, on-demand in the stack Region |

CloudFront serves the website and forwards `/api/*` to API Gateway without
caching API responses. Cookies and request headers are forwarded to the API.
There is no public S3 website endpoint. Do not upload `.env`, credentials,
private user databases or full PDFs to the website bucket.

The template uses `amazon.nova-lite-v1:0` through regional on-demand inference.
Lambda uses its AWS role to call Bedrock. Evaluate generated Hindi questions,
answer keys and explanations against trusted material before a larger rollout.

## Cost controls

The stack passes these defaults to the application:

| Setting | Default |
| --- | ---: |
| Monthly AI reservation budget | $15 |
| New generation jobs per UTC day, all students combined | 8 |
| New generation jobs per student per UTC day | 2 |
| AI reservation ceiling per job | $0.30 |
| Maximum output tokens per model call | 7,000 |
| Maximum UTF-8 prompt bytes per call | 64,000 |
| Retries after a failed generation batch | 1 |
| Concurrent worker invocations | 2 maximum by default; 1 with reserved concurrency |
| API request throttle | 5 requests/second, burst 10 |
| CloudWatch log retention | 7 days |

The application's reservations are conservative estimates for model calls,
including reviews and retries. They are not AWS invoices or a cap on your whole
AWS account. Lambda execution time, storage, requests, logs, authentication,
networking and other resources remain separately metered. Changing models or
prices requires reviewing the configured per-token reservation rates. AWS
Budgets alerts also do not stop spending.

Student attempts should normally use the starter bank and reusable saved
question sets. Fresh generation is the expensive path. Read the Usage view in
the app and AWS Billing after a small pilot before expanding access. Review
resources already consuming credits in your account; this stack cannot cap or
clean up unrelated services.

## Prerequisites

1. Install Python, AWS CLI v2 and AWS SAM CLI. For the build, use Docker Desktop
   with Linux containers or install `uv` and use `-WheelBuild`. The wheel build
   targets Python 3.12 and Amazon Linux x86-64.
2. Configure AWS CLI credentials using your normal AWS sign-in/profile, preferably
   temporary credentials. Do not put access keys in frontend files or commit them.
3. Use the Region assigned to your AWS project. The `ctet` profile uses
   **Asia Pacific (Sydney), `ap-southeast-2`**. The script reads the profile's
   Region by default. Nova Lite access is scoped to the stack Region.
4. Check the Bedrock model catalog/playground in that account and region. A test
   prompt is billable. Verify that your account can invoke Nova Lite v1 and that
   on-demand inference is available in the Region on your current plan.
5. Confirm that your account permits creating the listed services and allocating
   the Lambda concurrency in the template. AWS can impose lower quotas on new
   accounts. Do not upgrade to a paid account automatically to bypass a limit.

Lambda normally requires at least 100 concurrency units to remain unreserved.
The template therefore uses your account's unreserved pool by default, with SQS
limited to **two** workers and API Gateway throttled to five requests/second.
If your account quota supports reservations, add `-ReserveConcurrency` to reserve
five API slots and one worker slot. Confirm the quota in the Lambda console
rather than assuming a paid upgrade is required. Atomic application allowances
apply with either concurrency setting.

The deployment identity needs permission to manage CloudFormation/SAM resources,
pass the generated Lambda roles, and create the listed resources. The running
functions receive their own limited IAM roles. They do not inherit your CLI
credentials or an administrator role.

## Prepare locally without changing AWS

From PowerShell in the project folder:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe scripts\index_library.py
.\scripts\deploy_aws.ps1 -PrepareOnly
```

An already indexed library can be reused; rebuilding every PDF is unnecessary.
Preparation creates:

- `build/aws/`: application source, runtime requirements and public UI assets.
- `build/assets/index.sqlite3`: a fresh retrieval-only index containing
  `sources`, `chunks` and `chunks_fts`. It contains no attempts, answers, jobs or
  credentials. Local source filesystem paths are blanked.
- `build/assets/index-manifest.json`: counts, byte size and SHA-256 checksum.
- `build/assets/pyq/`: validated CTET/UPTET PDF references for the private assets
  bucket. The lightweight catalogue is included in the Lambda package; PDFs and
  original ZIP archives are excluded from the Lambda and public website bundle.

`scripts/prepare_aws.py` never loads `.env`, opens the source database read-only,
and does not call AWS. Keep generated build artifacts private: even a
retrieval-only index contains excerpts from your reference material.

For a code-only build when no library has been indexed yet:

```powershell
.\venv\Scripts\python.exe scripts\prepare_aws.py --skip-index
```

That is useful for validation, but live PDF generation needs the exported index.
The deployment script requires a complete export and passes its checksum to
both functions so downloads can be verified.

## Deploy when ready to consume credits

Start the Docker Linux engine, or use the wheel build:

```powershell
.\scripts\deploy_aws.ps1 -StackName abhyas-ctet-live -Profile ctet -WheelBuild
```

If the project drive is low on space, put the build assets and temporary files on a drive with room for the index, wheel package and staged PDFs.

```powershell
.\scripts\deploy_aws.ps1 -StackName abhyas-ctet-live -Profile ctet -Region ap-southeast-2 -WheelBuild -BuildRoot 'D:\AbhyasAwsBuild'
```

Use the following command to enable the Aurora reading cache and Nova Pro for
subject-wise generation. Full-paper generation uses Nova Lite to fit the
existing per-job budget.

```powershell
aws login --profile ctet --region ap-southeast-2
.\scripts\deploy_aws.ps1 -StackName abhyas-ctet-live -Profile ctet -Region ap-southeast-2 -WheelBuild -BuildRoot 'D:\AbhyasAwsBuild' -BedrockModelId 'amazon.nova-pro-v1:0' -EnableReadingDatabase
```

The script creates or reuses the stack's dedicated Aurora PostgreSQL Express
cluster, `abhyas-ctet-live-reading`. It verifies a range of zero to one ACU
with auto-pause after five idle minutes. Aurora usage can consume credits.
Its gateway uses verified TLS and IAM database authentication. Lambda has
access to the cache table via a dedicated database role. During database
startup or an outage, Related Reading retrieves directly from the chapter
index. Student records stay in DynamoDB. If the pilot ends, review the Aurora
cluster separately in RDS because the deployment script provisions it outside
CloudFormation.

The Bedrock activity requires submitting a prompt in the console playground.
Open the activity from Explore AWS, select Amazon Nova Pro and run one example
prompt. Check both activities in Explore AWS after using the playground and
creating the Aurora database.

Omit `-Profile` if your default CLI profile is already configured. The script:

1. Prepares the code/index without copying `.env` or private history.
2. Checks the AWS caller identity, validates the template and builds the Linux package.
3. Deploys the SAM stack, including IAM roles, without a separate preview server.
4. Uploads the verified chapter PDFs, retrieval index and website to the private buckets,
   invalidates the website cache and prints the CloudFront HTTPS URL.
5. Syncs the staged PYQ PDFs to the private assets bucket. Paper downloads use
   short-lived links after student authorization. Re-running the sync resumes
   missing uploads. S3 storage and downloads count toward AWS usage.

The first deployment may take several minutes. Share the URL after uploads and
checks succeed. To deploy with new AI generation paused, add
`-DisableGeneration`. Saved questions and starter tests remain usable.

Supplying `-BudgetEmail` creates an account-wide monthly usage-cost alert at
$15 and $24 (50% and 80% of the $30 budget), with credits excluded. This is
deliberately account-wide so existing resources are visible. Confirm receipt of
notifications and review the budget in AWS Billing. No email address is supplied
by default, so no alert resource is created unless you provide one.

For manual template validation after installing the SAM CLI:

```powershell
sam validate --lint --template-file infra/template.yaml --region ap-southeast-2
```

## First checks

1. Open the CloudFront URL. Check that English is the default and Hindi is
   selectable.
2. Register using an email address and password, then confirm the code Cognito
   emails you. A password needs at least 12 characters with upper/lowercase,
   a digit and a symbol. Cognito's default email service has sending quotas.
   Confirm the signup flow before inviting students.
3. Start a bank test, save answers, submit it and reload the results. Sign in as
   a second student and confirm each account has separate history. Cognito's
   stable user ID scopes attempts, scores, generation history and adaptive
   progress. Full mocks built from reviewed questions require enough approved
   questions at the selected difficulty.
4. Check the library source/chunk counts and perform a search.
5. Generate one 10-question subject test. Confirm progress, citations and a
   complete result. Inspect Bedrock access errors, queue depth, worker logs and
   the app's usage controls if it fails. Do not repeatedly retry a failing model.
6. Compare the recorded model token usage with AWS Billing when costs arrive.
   Billing and credit balances can lag. Estimate a full 150-question mock before
   enabling frequent fresh generation for students.

The current cloud deployment has no administrator dashboard for account deletion
or a data export workflow. Plan retention and student-data deletion before a
larger public launch. Cognito sign-in and per-user authorization are essential;
the local single-user development mode is not a public deployment mode.

## Updating the app or library

Run the deployment script again after changes. It does not delete user records.
The website uses hash routes, so refreshing a test URL still loads `index.html`.

Rebuild the local library only when reference materials change. A newly exported
index changes the checksum passed to Lambda. Deploy during a maintenance window:
there can be a short interval between the function update and its new index
upload. Avoid generating tests during that interval. Keep an older copy of the
private index if you need to roll back a library release.

The exporter does not migrate your local practice history into students'
accounts. Existing local history stays in your original database. Cloud students
start with separate account-scoped records.

## Pausing and ending the pilot

- Pause new AI generation by redeploying with `-DisableGeneration`. This stops
  accepting new live-generation work; inspect any already queued/running jobs.
- Monitor SQS dead-letter messages and failed jobs rather than leaving them to
  retry indefinitely. The queue has a finite retry policy and retention period.
- Delete the CloudFormation stack when you decide to stop hosting. Deletion
  intentionally **retains** the student table, Cognito user pool, assets bucket
  and website bucket to avoid silent loss of records. Those retained resources
  can still consume storage/other charges and need a deliberate backup/deletion
  decision. Retained buckets cannot simply be reused under a new stack's IDs.
- Review CloudFormation's retained-resource list, S3, DynamoDB, Cognito, SAM's
  deployment-artifact bucket, unrelated EC2/RDS resources, and AWS Billing.
  Ending this stack does not remove resources created for reward activities.

Never assume the Free Plan expiry will preserve data or keep the website online.
Export needed records before credits or the plan expire. Remaining credits do
not extend the account's Free Plan expiry date.

## Sources

- [AWS Free Plan and credits](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier.html)
- [Earning activity credits](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans-activities.html)
- [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)
- [Nova Lite model and inference options](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html)
- [DynamoDB pricing and provisioned free allowances](https://aws.amazon.com/dynamodb/pricing/)
- [Lambda pricing](https://aws.amazon.com/lambda/pricing/)
