"""Bounded child entry point for reading the parts list and the steps of one uploaded LDraw model (#1702, #1864)."""
import json
import sys

from brickwork.core.instruction_thumbnails import limit_child

MAX_NODES = 600_000     # the upload cap, much lower than the converter's
EXIT_REFUSED = 2        # the parser refused the model; the message is on stderr
EXIT_NO_MEMORY = 3


def step_count(model):
    """The number of steps `models3d.steps` lists for the whole model once it is converted; 0 for a model without step markers.

    The loader numbers the steps through the whole model, and a sub-model's own steps count at every place it is used. The steps
    view lists the numbers that hold a part, and it takes a model with every part at step 0 as one without step markers."""
    numbers = {row[2] for row in model.inst}
    return len(numbers) if any(numbers) else 0


def main(argv):
    """Print the lines, the warnings and the step count of one model as JSON; the exit code says how it went."""
    model_path, library_dir, memory, cpu = argv
    limit_child(memory=int(memory), cpu=int(cpu))
    try:
        from brickwork.core.model_parts import MAX_WARNINGS
        from brickwork.ldraw3d import load
        from brickwork.ldraw3d.parts import lines_of

        load.MAX_NODES = MAX_NODES
        model = load.load(model_path, library_dir)     # one parse for the lines and the steps
        warnings = list(model.warnings)
        if len(warnings) > MAX_WARNINGS:        # cut here: a 5 MB file of bad lines has millions
            warnings = warnings[:MAX_WARNINGS] + [f'{len(warnings) - MAX_WARNINGS} more warnings not shown']
        print(json.dumps({'lines': lines_of(model), 'warnings': warnings, 'steps': step_count(model)}))
    except MemoryError:
        return EXIT_NO_MEMORY
    except ValueError as error:
        sys.stderr.buffer.write(str(error).encode('utf-8', errors='replace'))
        return EXIT_REFUSED
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
