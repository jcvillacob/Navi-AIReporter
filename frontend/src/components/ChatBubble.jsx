import { useRef, useState } from "react";
import { Play, Square } from "lucide-react";

function AudioPlay({ src }) {
  const ref = useRef(null);
  const [playing, setPlaying] = useState(false);

  const toggle = () => {
    const el = ref.current;
    if (!el) return;
    if (playing) {
      el.pause();
      el.currentTime = 0;
    } else {
      el.play();
    }
  };

  return (
    <span className="audio-play" role="button" tabIndex={0} onClick={toggle}>
      <audio
        ref={ref}
        src={src}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
      />
      {playing ? <Square size={14} /> : <Play size={14} />}
      <span>Mensaje de voz</span>
    </span>
  );
}

function ChatBubble({ message }) {
  const isSystem = message.role === "system";
  const bubbleClass = `chat-bubble chat-bubble--${message.role || "system"}`;
  const alignClass =
    message.role === "user" ? "ml-auto" : isSystem ? "mx-auto" : "mr-auto";
  const sizeClass = isSystem ? "max-w-[62%] md:max-w-[52%] mb-2" : "max-w-[80%] mb-4";

  return (
    <div className={`${sizeClass} ${alignClass}`}>
      <div className={bubbleClass}>
        {message.audioUrl ? (
          <AudioPlay src={message.audioUrl} />
        ) : (
          <p className="chat-bubble__text">{message.text}</p>
        )}
        <p className="chat-bubble__time">{message.timestamp}</p>
      </div>
    </div>
  );
}

export default ChatBubble;
