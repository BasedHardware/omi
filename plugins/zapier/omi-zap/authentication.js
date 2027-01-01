module.exports = {
  type: 'custom',
  test: {
    params: { uid: '{{bundle.authData.uid}}' },
    headers: {
      'X-UID': '{{bundle.authData.uid}}',
      Authorization: 'Bearer {{bundle.authData.token}}',
    },
    removeMissingValuesFrom: { body: false, params: false },
    url: 'https://plugins-hhibjajaja-uc.a.run.app/zapier/me',
  },
  fields: [
    {
      helpText:
        'You can find the Secret Key in the Omi App under Explore > Apps > Zapier > Integration Instructions',
      computed: false,
      key: 'uid',
      required: true,
      label: 'Secret Key',
      type: 'password',
    },
    {
      helpText:
        'Copy the Integration Token from the Zapier setup page in Omi after connecting or generating a token.',
      computed: false,
      key: 'token',
      required: false,
      label: 'Integration Token',
      type: 'password',
    },
  ],
  customConfig: {},
};
