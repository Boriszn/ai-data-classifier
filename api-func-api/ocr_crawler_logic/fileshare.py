"""Azure Files (SMB) helpers."""

from dataclasses import dataclass
from typing import Iterator, List

from azure.storage.fileshare import ShareServiceClient
from datetime import timezone

@dataclass(frozen=True)
class FileItem:
    account_url: str
    share: str
    path: str
    name: str
    size: int
    content_type: str
    last_modified: str


def iter_files(connection_string: str, share_name: str, root_path: str = "") -> Iterator[FileItem]:
    svc = ShareServiceClient.from_connection_string(connection_string)
    share = svc.get_share_client(share_name)

    account_url = svc.url.rstrip("/")
    stack: List[str] = [root_path.strip("/")] if root_path else [""]

    while stack:
        cur = stack.pop()
        dir_client = share.get_directory_client(cur) if cur else share.get_directory_client("")

        for item in dir_client.list_directories_and_files():
            name = item["name"]
            is_dir = item["is_directory"]
            full = f"{cur}/{name}" if cur else name

            if is_dir:
                stack.append(full)
                continue

            fc = share.get_file_client(full)
            props = fc.get_file_properties()

            lm = getattr(props, "last_modified", None)
            lm_iso = lm.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if lm else None

            yield FileItem(
                account_url=account_url,
                share=share_name,
                path=full,
                name=full.split("/")[-1],
                size=int(getattr(props, "size", 0) or 0),
                content_type=str(getattr(getattr(props, "content_settings", None), "content_type", "") or ""),
                last_modified=lm_iso,
            )


def download_bytes(connection_string: str, share_name: str, path: str) -> bytes:
    svc = ShareServiceClient.from_connection_string(connection_string)
    share = svc.get_share_client(share_name)
    fc = share.get_file_client(path)
    return fc.download_file().readall()


def build_file_url(account_url: str, share: str, path: str) -> str:
    return f"{account_url}/{share}/{path}"
