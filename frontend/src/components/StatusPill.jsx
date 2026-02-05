function StatusPill({ status, label }) {
  const current = status || "idle";
  return (
    <span className={`status-pill status-pill--${current}`}>
      {label}
    </span>
  );
}

export default StatusPill;
