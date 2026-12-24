# SupplyGuard

SupplyGuard helps procurement teams assess supplier delays, estimate costs and compare backup suppliers. Reviewers can approve a mitigation plan and copy a draft reply.

The demo uses **synthetic data**. It does not send emails or place orders.

## Run locally

In Windows PowerShell with Git and Python 3.14 installed, run the following commands.

```powershell
git clone https://github.com/Teja-ctrl-maker/Saviours.git
cd Saviours
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --port 8794
```

Open the [dashboard](http://127.0.0.1:8794/) or [view example order HIST-058219](http://127.0.0.1:8794/intelligence?po=HIST-058219). Compare the two reports to see how a four-day delay led to a backup supplier recommendation.

The example works with the included data. To recalculate a delay or test approvals, follow the [full local setup guide](docs/LOCAL_GUIDE.md).

## Learn more

- [Dataset engineering](docs/LOCAL_GUIDE.md#dataset-engineering)
- [Machine learning and results](docs/LOCAL_GUIDE.md#machine-learning-and-evaluation)
- [Project structure](docs/PROJECT_STRUCTURE.md)
