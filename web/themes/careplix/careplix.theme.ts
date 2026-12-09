// The careplix theme. `astryx experimental theme editor` wrote this file once and never changes it again.
// The checked settings live in careplix.settings.json and the generated careplix.settings.ts;
// change them with `astryx experimental theme editor set careplix ...`. Add your own changes below: they win over the settings.
import {defineTheme} from '@astryxdesign/core/theme';
import {careplixSettings} from './careplix.settings';

export const careplixTheme = defineTheme({
  extends: careplixSettings,
  name: 'careplix',
});
