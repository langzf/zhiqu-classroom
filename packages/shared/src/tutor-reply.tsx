import { memo } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkBreaks from 'remark-breaks';
import remarkCjkFriendly from 'remark-cjk-friendly/parseOnly';
import remarkGfm from 'remark-gfm';
import './tutor-reply.css';

const plugins = [remarkGfm, remarkCjkFriendly, remarkBreaks];
const components: Components = {
  a: ({ href, children }) => href
    ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
    : <>{children}</>,
  // Never load third-party trackers embedded in a generated answer.
  img: ({ alt }) => <>{alt}</>,
  table: ({ children }) => (
    <div className="tutor-table" tabIndex={0} role="region" aria-label="表格">
      <table>{children}</table>
    </div>
  ),
};

export const TutorReply = memo(function TutorReply({ text, streaming = false }: {
  text: string;
  streaming?: boolean;
}) {
  if (streaming && !text.trim()) {
    return (
      <div className="tutor-thinking" role="status">
        思考中<span aria-hidden="true"><i /><i /><i /></span>
      </div>
    );
  }
  return (
    <div className="tutor-markdown" aria-busy={streaming}>
      <Markdown remarkPlugins={plugins} components={components} skipHtml>{text}</Markdown>
    </div>
  );
});
