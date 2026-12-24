# Vector Clocks Visualiser

CSC 4106 Parallel and Distributed Computing, Section B, project 55.

Several operating-system processes exchange messages and keep vector clocks. The program collects
their events, finds every pair of **concurrent** events in parallel, and draws the
**happens-before graph** with Graphviz.

![Textbook example](examples/textbook.png)

Grey arrows are the order inside one process, blue arrows are messages, and red dashed lines join
concurrent events. Blue boxes are sends and green boxes are receives.

## Install

You need Python 3.9 or newer and Graphviz.

**1. Graphviz**

| System | Command |
|---|---|
| Windows | `winget install Graphviz.Graphviz` (or the installer from graphviz.org) |
| macOS | `brew install graphviz` |
| Ubuntu / Debian | `sudo apt install graphviz` |

**2. Python packages**, from a terminal in this folder

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\Activate.ps1
```

If PowerShell refuses to run `Activate.ps1`, use `.venv\Scripts\activate.bat` from a Command Prompt.

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run in VS Code

1. **File > Open Folder** and choose this folder (the one that contains `README.md`).
2. Install the recommended Python extension if VS Code asks.
3. Do the install steps above in **Terminal > New Terminal**.
4. Press `Ctrl+Shift+P`, choose **Python: Select Interpreter**, and pick the one in `.venv`.
5. Open **Run and Debug** (`Ctrl+Shift+D`), choose an entry such as *1. Textbook example*, and press `F5`.

Pictures appear in `output/`. Open the `.html` file in a browser and click an event to colour its
past, its future and everything concurrent with it.

## Run from a terminal

```bash
python -m vclock run --scenario textbook --dashed     # 9 events, easy to check by hand
python -m vclock run --scenario conflict              # two clients write the same key
python -m vclock run --processes 5 --steps 8          # random messages between 5 processes
python -m vclock analyse output/random.json           # analyse a saved run again
python -m vclock run --help                           # all options
```

Two random runs with the same seed can differ, because the operating system decides when messages
arrive. Every run is saved as JSON so it can be analysed again.

## Tests

```bash
python -m pytest
```

The tests check that the parallel result is identical to the serial baseline for p = 1, 2, 4, 8 and
all three schedules. They also check the serial baseline against a method that uses no clocks at
all: following the edges of the graph.

## Scalability study

```bash
python -m benchmarks.run_study            # full study, about 5 minutes
python -m benchmarks.run_study --quick --out output/quick     # quick check that it works
python -m report.build_report --member "Name, ID" --member "Name, ID"
```

The study writes tables and charts to `results/`. The last command rebuilds `report/Report.docx`
from those results. It overwrites the file, so rebuild first and edit the text afterwards.
Close other programs and plug the laptop in before measuring.

![Speedup](results/speedup.png)
![Efficiency](results/efficiency.png)

The committed results come from the machine described in `results/environment.json`.

## Files

| Path | Contents |
|---|---|
| `vclock/clock.py` | vector clock rules and the happens-before comparison |
| `vclock/simulate.py` | the real processes, their inboxes and the scenarios |
| `vclock/trace.py` | events, saved runs, and the generator used for benchmarks |
| `vclock/detect.py` | serial baseline and the comparison kernel |
| `vclock/parallel.py` | worker team, shared memory, three schedules |
| `vclock/draw.py` | Graphviz drawing and the clickable page |
| `tests/` | correctness tests |
| `benchmarks/` | scalability study and charts |
| `report/` | report and the script that builds it |
