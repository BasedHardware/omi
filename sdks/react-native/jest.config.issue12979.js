// Standalone jest harness for the issue #12979 regression tests.
// The react-native jest preset requires @react-native/babel-preset (not
// installed) and its setup files ship Flow types that babel cannot parse
// without that preset. This scoped config keeps the tests independent of it.

module.exports = {
  testEnvironment: 'node',
  testMatch: ['<rootDir>/src/__tests__/**/*.test.ts'],
  transform: {
    '^.+\\.[jt]sx?$': [
      'babel-jest',
      {
        configFile: false,
        babelrc: false,
        presets: [
          ['@babel/preset-env', { targets: { node: 'current' } }],
          '@babel/preset-typescript',
        ],
      },
    ],
  },
};
