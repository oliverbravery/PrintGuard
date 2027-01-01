import { useState } from "react";
import { useFocusKept } from "../a11y";
import { INTRO, releasePages, shownPages, type GuidePage } from "../guide";
import { useStore } from "../store";
import { Dialog } from "./Dialog";
import { GuideEntry } from "./GuideDialog";
import { type Target, useGo } from "./Page";
import { Progress } from "./Progress";

interface PagedGuideProps {
  title: string;
  progressLabel: string;
  pages: GuidePage[];
  closingAction?: Target & { label: string };
}

export function PagedGuideDialog({ title, progressLabel, pages, closingAction }: PagedGuideProps) {
  const [page, setPage] = useState(0);
  const openDialog = useStore((s) => s.openDialog);
  const go = useGo();
  const close = () => openDialog(null);
  const last = page === pages.length - 1;
  const footer = useFocusKept<HTMLElement>();
  return (
    <Dialog title={title} onClose={close} fixed>
      <div className="flex h-full flex-col gap-4">
        <div aria-live="polite" className="grid min-h-0 flex-1 grid-rows-[minmax(0,1fr)]">
          {pages.map(({ section, version }, i) => (
            <div
              key={`${version}:${section.id}`}
              tabIndex={i === page ? 0 : undefined}
              className={`col-start-1 row-start-1 -mr-4 min-h-0 min-w-0 overflow-y-auto overscroll-contain pr-4 focus-visible:outline-offset-[-2px] ${i === page ? "page-swap" : ""}`}
              style={{ visibility: i === page ? undefined : "hidden" }}
              aria-hidden={i !== page}
              inert={i !== page}
            >
              <GuideEntry section={section} version={version} lead fill />
            </div>
          ))}
        </div>
        <footer ref={footer} className="hairline flex shrink-0 flex-wrap items-center gap-2 pt-4">
          <Progress label={progressLabel} value={page + 1} total={pages.length} className="min-w-24 flex-1" />
          <div className="ml-auto flex gap-2">
            {page > 0 && (
              <button className="btn" onClick={() => setPage(page - 1)}>
                Back
              </button>
            )}
            {last && closingAction && (
              <button className="btn" onClick={() => go(closingAction)}>
                {closingAction.label}
              </button>
            )}
            <button className="btn" onClick={close}>
              {last ? "Close" : "Skip"}
            </button>
            {!last && (
              <button className="btn btn-primary" onClick={() => setPage(page + 1)}>
                Next
              </button>
            )}
          </div>
        </footer>
      </div>
    </Dialog>
  );
}

export function IntroDialog() {
  const engine = useStore((s) => s.engine!);
  return <PagedGuideDialog title="How PrintGuard works" progressLabel="Introduction progress" pages={shownPages(engine, INTRO)} />;
}

export function WhatsNewDialog() {
  const engine = useStore((s) => s.engine!);
  const releases = useStore((s) => s.whatsNew);
  return (
    <PagedGuideDialog
      title="What's new"
      progressLabel="What's new progress"
      pages={releasePages(engine, releases)}
      closingAction={{ label: "Full changelog", dialog: "update" }}
    />
  );
}
