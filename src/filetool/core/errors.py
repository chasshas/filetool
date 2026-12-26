class FtError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류."""


class Cancelled(FtError):
    def __init__(self) -> None:
        super().__init__("작업을 취소했습니다.")
