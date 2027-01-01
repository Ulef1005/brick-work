"""The 12 Rebrickable dump files (and two optional ones) (`<dir>/<name>.csv.gz`): fingerprints and checked streaming reads."""
import csv
import gzip
import hashlib
import io
from pathlib import Path
import zlib

from .errors import DumpError

HEADERS = {
    'colors': 'id,name,rgb,is_trans,num_parts,num_sets,y1,y2',
    'elements': 'element_id,part_num,color_id,design_id',
    'inventories': 'id,version,set_num',
    'inventory_minifigs': 'inventory_id,fig_num,quantity',
    'inventory_parts': 'inventory_id,part_num,color_id,quantity,is_spare,img_url',
    'inventory_sets': 'inventory_id,set_num,quantity',
    'minifigs': 'fig_num,name,num_parts,img_url',
    'part_categories': 'id,name',
    'part_relationships': 'rel_type,child_part_num,parent_part_num',
    'parts': 'part_num,name,part_cat_id,part_material',
    'sets': 'set_num,name,year,theme_id,num_parts,img_url',
    'themes': 'id,name,parent_id',
}
# Two more Rebrickable files the catalogue reads when they are there (the LDraw ids of parts and colours, #1098). They are not in
# HEADERS: a download or a manifest made without them stays complete, and a changed column here never blocks a build.
OPTIONAL_HEADERS = {
    'part_mappings': 'part_num,ext_system,ext_id,is_export_id,is_import_id',
    'color_mappings': 'id,ext_system,ext_id,ext_descr,is_export_id,is_import_id',
}


class Dump:
    """Opens a dump directory (every required file must exist; the optional ones are read when present) and streams its rows;
    `files()` reports what was read."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.rows_read = {}
        self.fingerprint = {}
        self._data = {}
        self.unreadable = {}                                # optional files that exist but could not be read: {name: reason}
        for name in (*HEADERS, *OPTIONAL_HEADERS):
            path = self.path(name)
            if not path.is_file():
                if name in OPTIONAL_HEADERS:
                    continue
                raise DumpError(f'the Rebrickable dump {self.directory} lacks {path.name}')
            try:
                data = path.read_bytes()
            except OSError as exc:
                if name in OPTIONAL_HEADERS:
                    self.unreadable[name] = str(exc)
                    continue                                # unreadable optional file: the layer is skipped, the build goes on
                raise DumpError(f'{path.name} cannot be read: {exc}') from exc
            # The bytes hashed here are the bytes parsed later: a file replaced on disk meanwhile cannot be loaded under another hash.
            self._data[name] = data
            self.fingerprint[name] = (len(data), hashlib.sha256(data).hexdigest())

    def has(self, name):
        """Is this file in the directory (an optional one may not be)?"""
        return name in self.fingerprint

    def path(self, name):
        return self.directory / f'{name}.csv.gz'

    def rows(self, name, keep=False):
        """Yield the data rows of one file as lists of strings; the header is checked, rows are counted when read to the end.
        `keep` leaves the file's buffer in place for a later pass."""
        count = 0
        expected = HEADERS.get(name) or OPTIONAL_HEADERS[name]
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(self._data[name])) as raw, io.TextIOWrapper(raw, encoding='utf-8', newline='') as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if header is None or ','.join(header) != expected:
                    raise DumpError(f'{self.path(name).name}: header {header} differs from the expected {expected.split(",")}')
                width = len(header)
                for row in reader:
                    if len(row) != width:
                        raise DumpError(f'{self.path(name).name}: row {count + 2} has {len(row)} fields, expected {width}')
                    count += 1
                    yield row
        except (OSError, EOFError, UnicodeDecodeError, zlib.error, csv.Error) as exc:
            raise DumpError(f'{self.path(name).name} cannot be read: {exc}') from exc
        self.rows_read[name] = count
        if not keep:
            self._data.pop(name, None)              # the buffer is released once its rows have been consumed

    def files(self):
        """[{name, bytes, sha256, rows}] for every file; rows is known once the file has been read to the end."""
        return [{'name': f'{n}.csv.gz', 'bytes': self.fingerprint[n][0], 'sha256': self.fingerprint[n][1],
                 'rows': self.rows_read.get(n)} for n in self.fingerprint]
