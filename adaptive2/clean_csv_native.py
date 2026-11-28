import ctypes
import os
import sys


if sys.platform == "win32":
    _library_name = "clean_csv.dll"
    _path_type, _encode_path, _nul = ctypes.c_wchar_p, os.fsdecode, "\0"
elif sys.platform == "darwin":
    _library_name = "libclean_csv.dylib"
    _path_type, _encode_path, _nul = ctypes.c_char_p, os.fsencode, b"\0"
else:
    _library_name = "libclean_csv.so"
    _path_type, _encode_path, _nul = ctypes.c_char_p, os.fsencode, b"\0"

_library_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), _library_name)
_clean_file = ctypes.CDLL(_library_path).clean_csv_file
_clean_file.argtypes = (_path_type, _path_type, ctypes.c_int)
_clean_file.restype = ctypes.c_int


def clean_csv(input_path, output_path, *, drop_incomplete=False):
    """Clean one CSV and return 0 on success or 1 if the cleaner reports an error."""
    input_name = _encode_path(input_path)
    output_name = _encode_path(output_path)
    if _nul in input_name or _nul in output_name:
        raise ValueError("CSV paths cannot contain a null character")
    return _clean_file(input_name, output_name, bool(drop_incomplete))


if __name__ == "__main__":
    args = sys.argv[1:]
    drop_incomplete = len(args) == 3 and args[2] == "--drop-incomplete"
    if len(args) != 2 and not drop_incomplete:
        sys.exit("Usage: clean_csv_native.py INPUT.csv OUTPUT.csv [--drop-incomplete]")
    sys.exit(clean_csv(*args[:2], drop_incomplete=drop_incomplete))
