"""Bounded child entry point for reading the parts list of one uploaded LDraw model (#1702)."""
import json
import sys

from brickwork.core.instruction_thumbnails import limit_child

MAX_NODES = 600_000     # the upload cap, much lower than the converter's
EXIT_REFUSED = 2        # the parser refused the model; the message is on stderr
EXIT_NO_MEMORY = 3


def main(argv):
    model_path, library_dir, memory, cpu = argv
    limit_child(memory=int(memory), cpu=int(cpu))
    try:
        from brickwork.core.model_parts import MAX_WARNINGS
        from brickwork.ldraw3d import load
        from brickwork.ldraw3d.parts import parts_list

        load.MAX_NODES = MAX_NODES
        lines, warnings = parts_list(model_path, library_dir)
        if len(warnings) > MAX_WARNINGS:        # cut here: a 5 MB file of bad lines has millions
            warnings = warnings[:MAX_WARNINGS] + [f'{len(warnings) - MAX_WARNINGS} more warnings not shown']
        print(json.dumps({'lines': lines, 'warnings': warnings}))
    except MemoryError:
        return EXIT_NO_MEMORY
    except ValueError as error:
        sys.stderr.buffer.write(str(error).encode('utf-8', errors='replace'))
        return EXIT_REFUSED
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
