"""확장자 묶음."""

PDF = ("pdf",)
HWP = ("hwp", "hwpx")
IMAGE = ("jpg", "jpeg", "png", "webp", "avif", "heic", "heif", "gif", "bmp", "tif", "tiff", "ico")
VIDEO = ("mp4", "mov", "mkv", "webm", "avi", "wmv", "flv", "m4v", "ts", "mts", "m2ts", "mpg", "mpeg", "3gp")
AUDIO = ("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "wma", "aiff", "aif")
OFFICE = ("docx", "doc", "rtf", "odt", "xlsx", "xls", "xlsm", "csv", "pptx", "ppt", "ppsx")
ARCHIVE = ("zip", "7z", "rar", "tar", "tgz", "gz", "bz2", "xz", "tbz2", "txz", "iso")
TEXT = (
    "txt", "csv", "tsv", "srt", "smi", "sub", "ass", "vtt", "html", "htm", "xml", "json", "md", "log", "ini", "cfg", "yaml",
    "yml", "sql", "css", "js", "py", "c", "h", "cpp", "java", "bat", "ps1",
)

KINDS = {
    "pdf": PDF,
    "hwp": HWP,
    "image": IMAGE,
    "video": VIDEO,
    "audio": AUDIO,
    "office": OFFICE,
    "archive": ARCHIVE,
}


def ext_of(path) -> str:
    return path.suffix.lower().lstrip(".")


def kind_of(path) -> str:
    ext = ext_of(path)
    return next((kind for kind, exts in KINDS.items() if ext in exts), "other")
