/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        // Pink (Primary), rebuilt on the aunoo design accent #D84898.
        // 1-12 mirror --pink-1..12 in src/index.css. 50-950 replace Tailwind's default
        // pink, which the components use as pink-50/500/600 etc.
        pink: {
          1: '#fefafc',
          2: '#fcf2f8',
          3: '#fbedf5',
          4: '#f9e4f0',
          5: '#f6d7e8',
          6: '#f3c8e0',
          7: '#eca4cc',
          8: '#e276b2',
          9: '#d84898',  // Primary accent (design --accent)
          10: '#c93d8a', // design --accent-strong-hover
          11: '#a62d73', // design --pink-ink: pink text on light
          12: '#651249',
          50: '#fcf2f8',
          100: '#f9e4f0',
          200: '#f3c8e0',
          300: '#eca4cc',
          400: '#e276b2',
          500: '#d84898',
          600: '#c93d8a',
          700: '#a62d73',
          800: '#85245c',
          900: '#651249',
          950: '#3f0b2d',
        },
        // Radix Design System - Mauve (Neutral)
        mauve: {
          1: '#fdfcfd',
          2: '#faf9fb',
          3: '#f2eff3',
          4: '#eae7ec',
          5: '#e3dfe6',
          6: '#dbd8e0',
          7: '#d0cdd7',
          8: '#bcbac7',
          9: '#8e8c99',
          10: '#84828e',
          11: '#65636d',
          12: '#211f26',
        },
        // Radix Design System - Green (Success)
        green: {
          1: '#fbfefc',
          2: '#f2fcf5',
          3: '#e9f9ee',
          4: '#ddf3e4',
          5: '#ccebd7',
          6: '#b4dfc4',
          7: '#92ceac',
          8: '#5bb98c',
          9: '#30a46c',  // Primary success
          10: '#299764',
          11: '#18794e',
          12: '#153226',
        },
        // Radix Design System - Amber (Warning)
        amber: {
          1: '#fefdfb',
          2: '#fff9ed',
          3: '#fff4d5',
          4: '#ffecbc',
          5: '#ffe3a2',
          6: '#ffd386',
          7: '#f3ba63',
          8: '#ee9d2b',
          9: '#ffb224',  // Primary warning
          10: '#ffa01c',
          11: '#ad5700',
          12: '#4e2009',
        },
        // Radix Design System - Red (Error/Danger)
        red: {
          1: '#fffcfc',
          2: '#fff8f8',
          3: '#ffefef',
          4: '#ffe5e5',
          5: '#fdd8d8',
          6: '#f9c6c6',
          7: '#f3aeaf',
          8: '#eb9091',
          9: '#e5484d',  // Primary error
          10: '#dc3d43',
          11: '#cd2b31',
          12: '#381316',
        },
        // Radix Design System - Blue (Info)
        blue: {
          1: '#fbfdff',
          2: '#f5faff',
          3: '#edf6ff',
          4: '#e1f0ff',
          5: '#cee7fe',
          6: '#b7d9f8',
          7: '#96c7f2',
          8: '#5eb0ef',
          9: '#0091ff',  // Primary info
          10: '#0081f1',
          11: '#006adc',
          12: '#00254d',
        },
        // Gray: 50-700 follow the aunoo design neutrals (area-bg, sidebar-border,
        // text-muted, text-secondary). 800-950 stay dark because dark mode uses them
        // as surfaces.
        gray: {
          50: '#f4f5f9',
          100: '#ecedf3',
          200: '#e0e1e9',
          300: '#d8d9e0',
          400: '#b5b6bf',
          500: '#7b7c86',
          600: '#65636d',
          700: '#3d3a4a',
          800: '#211f26',
          900: '#1a181f',
          950: '#121015',
        },
      },
      spacing: {
        '1': '0.25rem',
        '2': '0.5rem',
        '3': '0.75rem',
        '4': '1rem',
        '5': '1.25rem',
        '6': '1.5rem',
        '7': '2rem',
        '8': '2.5rem',
        '9': '3rem',
      },
      borderRadius: {
        '1': '0.125rem',
        '2': '0.25rem',
        '3': '0.375rem',
        '4': '0.5rem',
        '5': '0.75rem',
        '6': '1rem',
      },
      fontSize: {
        '1': '0.75rem',
        '2': '0.875rem',
        '3': '1rem',
        '4': '1.125rem',
        '5': '1.25rem',
        '6': '1.5rem',
        '7': '1.75rem',
        '8': '2.25rem',
        '9': '3rem',
      },
      boxShadow: {
        'xs': '0 1px 2px rgba(0, 0, 0, 0.05)',
        'sm': '0 2px 5px rgba(0, 0, 0, 0.1)',
        'md': '0 4px 6px rgba(0, 0, 0, 0.1)',
        'lg': '0 10px 15px rgba(0, 0, 0, 0.1)',
        'xl': '0 20px 25px rgba(0, 0, 0, 0.15)',
      },
    },
  },
  plugins: [],
}
