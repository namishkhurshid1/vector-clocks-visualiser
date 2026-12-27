# Vector Clocks Visualiser

CSC 4106 Parallel and Distributed Computing, Section B, project 55.

Several operating-system processes exchange messages and keep vector clocks. The program collects
their events, finds every pair of **concurrent** events in parallel, and draws the
**happens-before graph** with Graphviz. It also has:

- a **live dashboard** in the browser
- a **TCP mode** that runs the processes on different laptops
- **bug detection**: races, and messages that arrive out of causal order
- **causal delivery**, which prevents the second kind of bug
- a scalability study: strong scaling, weak scaling, schedules, chunk sizes and a faster algorithm

![Dashboard](examples/dashboard.png)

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
5. Open **Run and Debug** (`Ctrl+Shift+D`), choose an entry such as *0. Live dashboard*, and press `F5`.

Pictures appear in `output/`. Open the `.html` file in a browser and click an event to colour its
past, its future and everything concurrent with it.

## Run from a terminal

```bash
python -m vclock web                                  # live dashboard, stop with Ctrl+C
python -m vclock run --scenario textbook --dashed     # 9 events, easy to check by hand
python -m vclock run --scenario conflict              # two clients write the same key
python -m vclock run --processes 5 --steps 8          # random messages between 5 processes
python -m vclock run --scenario overtake              # an answer arrives before its question
python -m vclock run --scenario overtake --causal     # the same with causal delivery
python -m vclock run --delay 30 --vars 2 --steps 10   # random delays and shared variables
python -m vclock run --kernel fast                    # single-counter comparison
python -m vclock analyse output/random.json           # analyse a saved run again
python -m vclock run --help                           # all options
```

Two random runs with the same seed can differ, because the operating system decides when messages
arrive. Every run is saved as JSON so it can be analysed again.

Local events labelled `read x` or `write x=1` count as accesses to variable `x` when looking for races.

## Run on two or three laptops

All laptops need the project and must be on the same Wi-Fi.

1. Find each laptop's IPv4 address: `ipconfig` on Windows, `ip addr` on Linux, `ifconfig` on macOS.
2. Write the list of nodes in the same order on every laptop. The position in the list is the node's id.
3. Start one node per laptop. Example for two laptops:

```bash
# laptop A (192.168.1.5)
python -m vclock node --id 0 --peers 192.168.1.5:5050,192.168.1.7:5050 --steps 8
# laptop B (192.168.1.7)
python -m vclock node --id 1 --peers 192.168.1.5:5050,192.168.1.7:5050 --steps 8
```

Nodes wait up to two minutes for each other. Node 0 collects the events and writes the graph to `output/`.
If Windows asks about the firewall, allow Python on **private** networks. University Wi-Fi often blocks
laptops from reaching each other; a phone hotspot usually works. The connection has no password or
encryption, so use it only on a network you trust.

To try it on one laptop, open two terminals and use `127.0.0.1:5050,127.0.0.1:5051`.

## Tests

```bash
python -m pytest
```

The tests check that the parallel result is identical to the serial baseline for p = 1, 2, 4, 8 and
all three schedules, with both comparison methods. They also check the serial baseline against a
method that uses no clocks at all: following the edges of the graph. Causal delivery, TCP nodes and
the dashboard are tested too.

## Scalability study

```bash
python -m benchmarks.run_study            # full study, 5 to 10 minutes
python -m benchmarks.run_study --quick --out output/quick     # quick check that it works
python -m report.build_report --member "Name, ID" --member "Name, ID"
```

The study writes tables and charts to `results/`. The last command rebuilds `report/Report.docx`
from those results. It overwrites the file, so rebuild first and edit the text afterwards.
Close other programs and plug the laptop in before measuring.

![Speedup](results/speedup.png)
![Efficiency](results/efficiency.png)
![Strong and weak scaling](results/weak.png)

The committed results come from the machine described in `results/environment.json`.

## Files

| Path | Contents |
|---|---|
| `vclock/clock.py` | vector clock rules and the happens-before comparison |
| `vclock/simulate.py` | the real processes, delays, causal delivery and the scenarios |
| `vclock/net.py` | the same nodes over TCP |
| `vclock/bugs.py` | races and overtaken messages |
| `vclock/trace.py` | events, saved runs, and the generator used for benchmarks |
| `vclock/detect.py` | serial baseline, full and fast comparison |
| `vclock/parallel.py` | worker team, shared memory, three schedules |
| `vclock/draw.py` | Graphviz drawing and the clickable page |
| `vclock/web.py`, `dashboard.html` | live dashboard |
| `tests/` | correctness tests |
| `benchmarks/` | scalability study and charts |
| `report/` | report and the script that builds it |
