export function GuideLink() {
  return (
    <a
      className="guide-link"
      href="/guide.html"
      target="_blank"
      rel="noopener noreferrer"
      title="新しいタブで開きます"
    >
      操作ガイド
      <svg
        aria-hidden="true"
        width="14"
        height="14"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M9 2h5v5M14 2 7 9M6 3H2v11h11v-4" />
      </svg>
    </a>
  );
}
