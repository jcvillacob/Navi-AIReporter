import { useRef, useState } from "react";
import { Mic, MicOff } from "lucide-react";

const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

function VoiceInput({ onResult }) {
  const [listening, setListening] = useState(false);
  const recognitionRef = useRef(null);

  const startListening = () => {
    if (!SpeechRecognition) {
      onResult("Tu navegador no soporta dictado por voz.");
      return;
    }

    if (!recognitionRef.current) {
      const recognition = new SpeechRecognition();
      recognition.lang = "es-CO";
      recognition.interimResults = false;
      recognition.maxAlternatives = 1;
      recognition.onresult = (event) => {
        const text = event.results[0][0].transcript;
        onResult(text);
      };
      recognition.onend = () => setListening(false);
      recognitionRef.current = recognition;
    }

    recognitionRef.current.start();
    setListening(true);
  };

  const stopListening = () => {
    recognitionRef.current?.stop();
    setListening(false);
  };

  return (
    <button
      type="button"
      onClick={listening ? stopListening : startListening}
      className="flex items-center gap-2 text-xs md:text-sm text-[color:var(--text-tertiary)] hover:text-[color:var(--text-primary)]"
    >
      {listening ? <MicOff size={18} /> : <Mic size={18} />}
      {listening ? "Detener dictado" : "Dictar reporte"}
    </button>
  );
}

export default VoiceInput;
