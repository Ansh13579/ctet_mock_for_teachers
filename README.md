# Abhyas · CTET and UPTET Mock Tests

**[Open the live application](https://d1obvtaf3jr4mc.cloudfront.net)**

Abhyas helps future teachers practise for CTET and UPTET with timed mock tests, saved progress, and explanations after submission.

## Start practising

1. Register with your email and confirm your account.
2. Choose subject practice or a full mock, then select CTET or UPTET and an available test.
3. Submit your answers to see your score, review mistakes, and open related reading where available.

The interface defaults to English. Choose **हिन्दी** to display supported questions, choices, and explanations in Hindi. You can switch during a test and keep your answers and timer. English comprehension stays in English.

## Mock test formats

| Format | Coverage | Questions | Time |
| --- | --- | ---: | ---: |
| Numbered subject mock | Hindi, Child Development & Pedagogy (CDP), or Social Studies | 30 | 25 minutes |
| Custom subject practice | Hindi, CDP, or Social Studies | 10, 20, or 30 | 1 minute per question |
| Paper I | CDP, Hindi, English, Mathematics, and Environmental Studies | 150 | 2 hours 30 minutes |
| Paper II · Social Studies | CDP, Hindi, English, and Social Studies | 150 | 2 hours 30 minutes |
| Paper II · Mathematics & Science | CDP, Hindi, English, Mathematics, and Science | 150 | 2 hours 30 minutes |

Each correct answer earns one mark. There is no negative marking. Full mocks use Hindi as Language I and English as Language II.

Numbered mocks draw from reviewed questions and avoid repeats within each series. The app tracks your attempts and offers the next available mock. The number of complete sets depends on the exam, subject, paper, and difficulty. [Verified mock inventory](docs/MOCK_INVENTORY.md)

## Study and review

- **Previous Papers** browses the available CTET and regular UPTET papers and answer keys by exam and year.
- **Related Reading** suggests textbook chapters for selected Hindi, CDP, and Social Studies questions. [Chapter sources and matching](docs/RELATED_READING.md)
- **Custom practice** can use the starter bank, saved AI question sets, or generation from indexed study materials. LangChain retrieves relevant excerpts, and Amazon Bedrock generates and checks questions against them. [Generation setup and limits](docs/AWS_DEPLOYMENT.md#cost-controls)

## For developers

On Windows, install Python 3.12 and run this from the project folder in PowerShell.

```powershell
.\start.ps1
```

The script creates a virtual environment, installs dependencies, copies [the example settings](.env.example) if needed, and starts the development server. Use the address printed in the terminal. Keep real credentials in your local environment or AWS profile. Git ignores the local `.env` file.

| Area | Where to look |
| --- | --- |
| English and Hindi browser interface | [web/](web/) |
| FastAPI routes and exam logic | [app/main.py](app/main.py), [app/exams.py](app/exams.py) |
| Verified mock selection | [app/mock_catalogue.py](app/mock_catalogue.py) |
| PDF retrieval and question generation | [app/library.py](app/library.py), [app/rag.py](app/rag.py) |
| AWS infrastructure and deployment | [infra/template.yaml](infra/template.yaml), [AWS deployment guide](docs/AWS_DEPLOYMENT.md) |

The deployed site uses CloudFront and S3 for the interface, API Gateway and Lambda for the backend, Cognito for sign-in, and DynamoDB for student progress. The local development app uses SQLite.

### Maintainer guides

- [Question ingestion, answer verification, and adaptive full mocks](docs/QUESTION_PIPELINE.md)
- [Optional local topic learning](docs/LEARNING.md)
- [Related Reading coverage and validation](docs/READING_VALIDATION.md)

Abhyas is an independent practice project for CTET and UPTET.
