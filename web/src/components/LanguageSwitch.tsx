import { language, setLanguage } from '../i18n';

export function LanguageSwitch() {
  const next = language === 'ru' ? 'en' : 'ru';
  return (
    <button
      type="button"
      className="language-switch"
      lang={next}
      aria-label={next === 'en' ? 'Switch to English' : 'Переключить на русский'}
      onClick={() => setLanguage(next)}
    >
      {next.toUpperCase()}
    </button>
  );
}

/** Interface language as a labelled setting, for the workspace settings page. */
export function LanguageChoice() {
  const label = language === 'ru' ? 'Язык интерфейса' : 'Interface language';
  return (
    <div className="language-choice" role="group" aria-label={label}>
      <span>{label}</span>
      <div className="language-segments">
        {(
          [
            ['ru', 'Русский'],
            ['en', 'English'],
          ] as const
        ).map(([code, name]) => (
          <button
            key={code}
            type="button"
            lang={code}
            aria-pressed={language === code}
            onClick={() => language !== code && setLanguage(code)}
          >
            {name}
          </button>
        ))}
      </div>
    </div>
  );
}
