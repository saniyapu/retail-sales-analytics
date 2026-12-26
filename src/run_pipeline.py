"""Run the retail analytics pipeline in the required order"""

from pathlib import Path
import subprocess
import sys
import time


SCRIPTS = ("inspect_data.py", 
           "validate_data.py",
           "profile_exceptions.py",
           "build_database.py",
           "build_analytics.py",
           "export_reports.py",
           "export_order_items.py")


def main():
    source_directory = Path(__file__).resolve().parent
    project_directory = source_directory.parent

    missing = [name
               for name in SCRIPTS
               if not (source_directory / name).is_file()]

    if missing:
        print("ERROR: Required scripts are missing:", flush=True)
        for name in missing:
            print(f"  {name}", flush=True)
        return 1

    started = time.perf_counter()

    for position, name in enumerate(SCRIPTS, start=1):
        print(f"\n[{position}/{len(SCRIPTS)}] Running {name}", flush=True)

        try:
            result = subprocess.run(
                [sys.executable, str(source_directory / name)], cwd=project_directory, check=False)
        except OSError as error:
            print(f"ERROR: Could not start {name}: {error}", flush=True)
            return 1

        if result.returncode != 0:
            print(f"\nFAILED: {name} exited with code "
                  f"{result.returncode}. Pipeline stopped.",
                  flush=True)
            return 1

    elapsed = time.perf_counter() - started

    print(f"\nSUCCESS: All {len(SCRIPTS)} scripts completed "
          f"in {elapsed:.1f} seconds.",
          flush=True,)
    print("Next: open the Power BI report, select Home > Refresh, "
          "and save.",
          flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nPipeline interrupted.", flush=True)
        sys.exit(130)