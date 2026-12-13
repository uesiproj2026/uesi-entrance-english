"""Expose CLI activity in Streamlit without displaying command input or output."""
from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic

import streamlit as st


class CodexJob:
    def __init__(self, operation, argument):
        self.started = monotonic()
        self.events = []
        self.report("依頼を準備")
        executor = ThreadPoolExecutor(max_workers=1)
        self.future = executor.submit(operation, argument, report=self.report)
        executor.shutdown(wait=False)

    def report(self, label):
        self.events.append(f"{int(monotonic() - self.started):>3}秒  {label}")

    def display(self, title):
        with st.status(title, expanded=True) as status:
            log = st.empty()
            while not self.future.done():
                elapsed = int(monotonic() - self.started)
                status.update(label=f"{title} · {elapsed}秒")
                log.text("\n".join(self.events[-10:]))
                wait([self.future], timeout=0.5)
            log.text("\n".join(self.events[-10:]))
            if self.future.exception():
                status.update(label=title + "に失敗", state="error", expanded=True)
            else:
                status.update(label=title + "が完了", state="complete", expanded=False)
        return self.future.result()
