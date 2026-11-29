from .hidden_process import scrub_nvda_sys_path

scrub_nvda_sys_path()

from .server import main  # noqa: E402

main()
